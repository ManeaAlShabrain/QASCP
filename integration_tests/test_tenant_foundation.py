"""Live HTTPS/OIDC/PostgreSQL tests against the installed QASCP wheel."""

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
from importlib.resources import files
import json
import os
from pathlib import Path
import subprocess
import secrets
import sys
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import jwt
from jwt.algorithms import RSAAlgorithm
from cryptography.hazmat.primitives.asymmetric import rsa
import jsonschema
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

import qascp
from qascp.config import Settings
from qascp.database import Tenancy
from qascp.identity import IdentityError, OIDC
from qascp.migrate import migrate
from support import ACTOR, Lab, ROOT, TENANTS, database_container, port


class TenantFoundation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lab = Lab.__new__(Lab)
        cls.addClassCleanup(cls.lab.close)
        cls.lab.__init__()
        cls.schema = json.loads((ROOT/"contracts/p2/foundation-openapi-0.1.json").read_text())

    def admin(self, statement, params=()):
        with psycopg.connect(self.lab.admin) as conn:
            cursor = conn.execute(statement, params)
            return cursor.fetchall() if cursor.description else []

    def oidc(self):
        return OIDC(self.lab.issuer.url, "qascp-api", str(self.lab.folder/"ca.crt"))

    def test_01_real_https_two_tenants_and_persisted_contract_audit(self):
        status = self.admin("SELECT pg_read_file('/proc/self/status')")[0][0]
        uid = next(line for line in status.splitlines() if line.startswith("Uid:"))
        self.assertNotEqual(uid.split()[1], "0", "PostgreSQL must drop root privileges")
        for index, tenant in enumerate(TENANTS):
            response = self.lab.request(tenant)
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            jsonschema.Draft202012Validator(self.schema["components"]["schemas"]["CurrentTenant"],
                                            format_checker=jsonschema.FormatChecker()).validate(body)
            self.assertEqual(body["tenant_id"], tenant)
            self.assertEqual(body["display_name"], "Synthetic Tenant "+str(index))
            self.assertEqual(body["actor_id"], ACTOR)
            self.assertEqual(response.headers["cache-control"], "no-store")
            row = self.admin("SELECT tenant_id::text, actor_id::text, outcome, schema_version FROM qascp.access_audit WHERE correlation_id=%s", (body["correlation_id"],))
            self.assertEqual(row, [(tenant, ACTOR, "succeeded", "1.0")])

    def test_02_authentication_invalid_tokens_leave_no_audit(self):
        before = self.admin("SELECT count(*) FROM qascp.access_audit")[0][0]
        now = int(time.time())
        cases = ["invalid", self.lab.issuer.token(iss="https://other.invalid"), self.lab.issuer.token(aud="other"),
                 self.lab.issuer.token(exp=now-60, iat=now-360), self.lab.issuer.token(iat=now+100, exp=now+400),
                 self.lab.issuer.token(nbf=now+100), self.lab.issuer.token(amr=["pwd"]),
                 self.lab.issuer.token(exp=True), self.lab.issuer.token(exp=now+7200), self.lab.issuer.token(sub=""),
                 self.lab.issuer.token(nbf="tomorrow"), "x"*16385]
        claims = {"iss": self.lab.issuer.url, "aud": "qascp-api", "sub": "same-subject", "iat": now, "exp": now+300, "amr": ["mfa"]}
        cases += [jwt.encode(claims, "synthetic-nonsecret-hmac-input-32-bytes", algorithm="HS256", headers={"kid": "initial", "typ": "at+jwt"}),
                  jwt.encode(claims, self.lab.issuer.key, algorithm="RS256", headers={"kid": "initial", "typ": "JWT"}),
                  jwt.encode(claims, self.lab.issuer.key, algorithm="RS256", headers={"kid": "initial", "typ": "at+jwt", "jku": self.lab.issuer.url+"/jwks"})]
        wrong_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cases.append(jwt.encode(claims, wrong_key, algorithm="RS256", headers={"kid": "initial", "typ": "at+jwt"}))
        original = self.lab.issuer.token()
        header, payload, signature = original.split(".")
        changed = ("A" if signature[0] != "A" else "B")+signature[1:]
        cases.append(".".join((header, payload, changed)))
        for token in cases:
            with self.subTest(length=len(token)):
                result = self.lab.request(token=token)
                self.assertEqual(result.status_code, 401)
                self.assertNotIn(token[:40], result.text)
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.access_audit")[0][0], before)
        self.assertEqual(self.lab.client.get("/api/v2/tenancy/current").status_code, 401)

    def test_03_selectors_and_identity_not_token_roles(self):
        self.assertEqual(self.lab.request(str(uuid4())).status_code, 403)
        self.assertEqual(self.lab.request("malformed").status_code, 400)
        self.assertEqual(self.lab.request(headers={"X-Tenant-ID": ""}).status_code, 400)
        self.assertEqual(self.lab.request(params={"tenant_id": TENANTS[1]}).status_code, 400)
        # Tenant and role claims cannot override current server-owned membership.
        self.assertEqual(self.lab.request(token=self.lab.issuer.token(sub="unregistered", roles=["admin"], tenant_id=TENANTS[0])).status_code, 403)
        self.assertEqual(self.lab.request(token=self.lab.issuer.token(roles=["admin"], tenant_id=TENANTS[1])).json()["tenant_id"], TENANTS[0])
        headers = [("Authorization", "Bearer "+self.lab.issuer.token()), ("X-Tenant-ID", TENANTS[0]), ("X-Tenant-ID", TENANTS[1])]
        self.assertEqual(self.lab.client.get("/api/v2/tenancy/current", headers=headers).status_code, 400)
        self.assertEqual(self.lab.client.request("GET", "/api/v2/tenancy/current", content=b"unexpected",
                         headers={"Authorization": "Bearer "+self.lab.issuer.token(), "X-Tenant-ID": TENANTS[0]}).status_code, 400)

    def test_04_revocation_permission_and_workload_separation(self):
        token = self.lab.issuer.token()
        for updates in ("active=false", "permissions=ARRAY[]::text[]", "actor_type='workload'"):
            try:
                self.admin("UPDATE qascp.membership SET "+updates+", authorization_version=authorization_version+1 WHERE tenant_id=%s", (TENANTS[0],))
                self.assertEqual(self.lab.request(token=token).status_code, 403)
            finally:
                self.admin("UPDATE qascp.membership SET active=true, permissions=ARRAY['tenancy:read'], actor_type='user', authorization_version=authorization_version+1 WHERE tenant_id=%s", (TENANTS[0],))
        self.assertEqual(self.lab.request(token=token).status_code, 200)

    def test_05_rls_missing_and_forged_context_joins_same_actor(self):
        with psycopg.connect(self.lab.connections[TENANTS[0]], autocommit=True) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.tenant_profile").fetchone()[0], 0)
            for tenant, expected in ((TENANTS[1], 0), (TENANTS[0], 1)):
                with conn.transaction():
                    conn.execute("SELECT set_config('qascp.tenant_id',%s,true)", (tenant,))
                    self.assertEqual(conn.execute("SELECT count(*) FROM qascp.tenant_profile").fetchone()[0], expected)
                    rows = conn.execute("SELECT p.tenant_id::text,m.actor_id::text FROM qascp.tenant_profile p JOIN qascp.membership m USING(tenant_id)").fetchall()
                    self.assertEqual(rows, [(TENANTS[0], ACTOR)] if expected else [])

    def test_06_no_role_escalation_ddl_temporary_shadow_or_audit_mutation(self):
        with psycopg.connect(self.lab.connections[TENANTS[0]], autocommit=True) as conn:
            prohibited = ["SET ROLE qascp_owner", "SET ROLE qascp_metadata", "SET ROLE qascp_migrator",
                          "SET ROLE qascp_t_"+TENANTS[1].replace("-", ""), "SET SESSION AUTHORIZATION postgres",
                          "CREATE TEMP TABLE role_tenant(x int)", "CREATE TABLE public.unauthorized(x int)",
                          "SELECT * FROM qascp_meta.role_tenant", "SELECT * FROM qascp.access_audit",
                          "SELECT * FROM qascp.operator_audit", "DELETE FROM qascp.operator_audit",
                          "UPDATE qascp.operator_audit SET outcome='succeeded'", "TRUNCATE qascp.operator_audit",
                          "INSERT INTO qascp.operator_audit DEFAULT VALUES",
                          "SELECT * FROM public.qascp_bootstrap_audit", "DELETE FROM public.qascp_bootstrap_audit",
                          "INSERT INTO public.qascp_bootstrap_audit DEFAULT VALUES",
                          "UPDATE public.qascp_bootstrap_audit SET outcome='succeeded'", "TRUNCATE public.qascp_bootstrap_audit",
                          "SELECT * FROM public.qascp_migration_audit", "INSERT INTO public.qascp_migration_audit DEFAULT VALUES",
                          "UPDATE public.qascp_migration_audit SET outcome='succeeded'", "DELETE FROM public.qascp_migration_audit",
                          "TRUNCATE public.qascp_migration_audit", "SELECT * FROM public.qascp_migrations",
                          "UPDATE qascp.membership SET active=true", "DELETE FROM qascp.access_audit",
                          "TRUNCATE qascp.access_audit", "ALTER TABLE qascp.membership DISABLE ROW LEVEL SECURITY",
                          "CREATE ROLE unauthorized"]
            for statement in prohibited:
                with self.subTest(statement=statement), self.assertRaises(psycopg.Error):
                    conn.execute(statement)

    def test_07_cross_tenant_composite_foreign_key_and_audit_insert_policy(self):
        actor_b = str(uuid4())
        self.admin("INSERT INTO qascp.membership VALUES (%s,%s,%s,'only-b','user',true,1,ARRAY['tenancy:read'])", (TENANTS[1], actor_b, self.lab.issuer.url))
        try:
            with psycopg.connect(self.lab.connections[TENANTS[0]], autocommit=True) as conn:
                for target, actor in ((TENANTS[1], ACTOR), (TENANTS[0], actor_b)):
                    with self.subTest(target=target, actor=actor), self.assertRaises(psycopg.Error):
                        with conn.transaction():
                            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)", (TENANTS[0],))
                            conn.execute("INSERT INTO qascp.access_audit VALUES (%s,%s,'1.0',%s,'user','1','tenancy.read','tenant',%s,'succeeded',now(),%s)", (target, str(uuid4()), actor, target, str(uuid4())))
        finally:
            self.admin("DELETE FROM qascp.membership WHERE tenant_id=%s AND actor_id=%s", (TENANTS[1], actor_b))

    def test_08_sequential_concurrent_pool_reuse_and_reset(self):
        for index in range(12):
            tenant = TENANTS[index%2]
            self.assertEqual(self.lab.request(tenant).json()["tenant_id"], tenant)
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(lambda i: (TENANTS[i%2], self.lab.request(TENANTS[i%2])), range(24)))
        for tenant, response in results:
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["tenant_id"], tenant)
        tenancy = Tenancy(self.lab.connections)
        tenancy.open()
        try:
            pool = tenancy.pools[TENANTS[0]]
            with pool.connection() as conn:
                conn.execute("SELECT set_config('qascp.tenant_id',%s,false)", (TENANTS[1],))
                conn.execute("SET application_name='changed-by-test'")
            with pool.connection() as conn:
                self.assertIn(conn.execute("SELECT current_setting('qascp.tenant_id',true)").fetchone()[0], (None, ""))
                self.assertNotEqual(conn.execute("SHOW application_name").fetchone()[0], "changed-by-test")
        finally:
            tenancy.close()

    def test_09_audit_insert_outage_and_commit_failure_block_success(self):
        role = sql.Identifier("qascp_t_"+TENANTS[0].replace("-", ""))
        before = self.admin("SELECT count(*) FROM qascp.access_audit")[0][0]
        try:
            self.admin(sql.SQL("REVOKE INSERT ON qascp.access_audit FROM {}").format(role))
            self.assertEqual(self.lab.request().status_code, 503)
            self.assertEqual(self.admin("SELECT count(*) FROM qascp.access_audit")[0][0], before)
        finally:
            self.admin(sql.SQL("GRANT INSERT ON qascp.access_audit TO {}").format(role))
        self.admin("CREATE FUNCTION qascp.test_commit_failure() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic commit failure'; END $$")
        self.admin("CREATE CONSTRAINT TRIGGER test_commit_failure AFTER INSERT ON qascp.access_audit DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION qascp.test_commit_failure()")
        try:
            self.assertEqual(self.lab.request().status_code, 503)
            self.assertEqual(self.admin("SELECT count(*) FROM qascp.access_audit")[0][0], before)
        finally:
            self.admin("DROP TRIGGER test_commit_failure ON qascp.access_audit")
            self.admin("DROP FUNCTION qascp.test_commit_failure()")
        self.assertEqual(self.lab.request().status_code, 200)

    def test_10_migration_idempotence_drift_and_separate_roles(self):
        first = self.admin("SELECT version,sha256,applied_at FROM public.qascp_migrations ORDER BY version")
        migrate(self.lab.migrator)
        self.assertEqual(first, self.admin("SELECT version,sha256,applied_at FROM public.qascp_migrations ORDER BY version"))
        try:
            self.admin("UPDATE public.qascp_migrations SET sha256=%s WHERE version=%s", ("0"*64, first[0][0]))
            with self.assertRaises(ValueError):
                migrate(self.lab.migrator)
        finally:
            self.admin("UPDATE public.qascp_migrations SET sha256=%s WHERE version=%s", (first[0][1], first[0][0]))
        with self.assertRaises(ValueError):
            migrate(self.lab.connections[TENANTS[0]])
        with psycopg.connect(self.lab.migrator) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.tenant_profile").fetchone()[0], 0)
        with psycopg.connect(self.lab.admin) as conn:
            conn.execute("SET ROLE qascp_metadata")
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                conn.execute("SELECT * FROM qascp.tenant_profile")

    def test_11_installed_artifact_without_fixtures(self):
        self.assertNotIn(str(ROOT/"src"), str(Path(qascp.__file__).resolve()))
        package = files("qascp")
        self.assertTrue(package.joinpath("migrations/001_tenancy.sql").is_file())
        self.assertFalse(package.joinpath("integration_tests").is_dir())
        for url in ("/docs", "/redoc", "/openapi.json", "/config", "/api/v2/assets"):
            self.assertEqual(self.lab.client.get(url).status_code, 404)

    def test_12_identity_tls_origin_issuer_and_refresh_fail_closed(self):
        with self.assertRaises(IdentityError):
            OIDC(self.lab.issuer.url, "qascp-api").verify(self.lab.issuer.token())
        try:
            for document in ({"issuer": "https://other.invalid", "jwks_uri": self.lab.issuer.url+"/jwks"},
                             {"issuer": self.lab.issuer.url, "jwks_uri": "https://other.invalid/jwks"}):
                self.lab.issuer.document_override = document
                with self.assertRaises(IdentityError):
                    self.oidc().verify(self.lab.issuer.token())
        finally:
            self.lab.issuer.document_override = None
        verifier = self.oidc()
        verifier.verify(self.lab.issuer.token())
        self.lab.issuer.outage = True
        try:
            # Valid cached key is bounded; after expiry there is no stale-key fallback.
            verifier.verify(self.lab.issuer.token())
            verifier.expires, verifier.last_refresh = 0, float("-inf")
            with self.assertRaises(IdentityError):
                verifier.verify(self.lab.issuer.token())
        finally:
            self.lab.issuer.outage = False

    def test_13_key_rotation_unknown_key_throttle_and_duplicate_json(self):
        verifier = self.oidc()
        verifier.verify(self.lab.issuer.token())
        old_key, old_kid = self.lab.issuer.key, self.lab.issuer.kid
        try:
            self.lab.issuer.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            self.lab.issuer.kid = "rotated"
            token = self.lab.issuer.token()
            with self.assertRaises(IdentityError):
                verifier.verify(token)
            verifier.last_refresh = float("-inf")
            verifier.verify(token)
            malformed = base64.urlsafe_b64encode(b'{"alg":"RS256","alg":"none"}').rstrip(b'=').decode()+".e30.AA"
            with self.assertRaises(IdentityError):
                verifier.verify(malformed)
        finally:
            self.lab.issuer.key, self.lab.issuer.kid = old_key, old_kid

    def test_14_failure_responses_never_contain_secret_or_request_values(self):
        response = self.lab.request(token="sensitive-token-sentinel")
        self.assertEqual(set(response.json()), {"error", "correlation_id"})
        self.assertNotIn("sensitive-token-sentinel", response.text)
        self.assertTrue(response.headers.get("www-authenticate"))
        self.lab.log.flush()
        logs = (self.lab.folder/"service.log").read_text(errors="replace")
        for secret in [*self.lab.passwords, "sensitive-token-sentinel"]:
            self.assertNotIn(secret, logs)

    def test_15_postgres_certificate_and_hostname_denial(self):
        invalid_ca = self.lab.folder/"untrusted-ca.crt"
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        # A syntactically valid unrelated CA from a separately generated test lab.
        from support import material
        other = self.lab.folder/"other-ca"
        other.mkdir()
        material(other)
        invalid_ca.write_bytes((other/"ca.crt").read_bytes())
        for change in ({"host": "127.0.0.1"}, {"sslrootcert": str(invalid_ca)}):
            with self.subTest(change=list(change)), self.assertRaises(psycopg.OperationalError):
                psycopg.connect(make_conninfo(self.lab.connections[TENANTS[0]], **change))

    def test_16_oidc_redirect_slow_exchange_and_cache_concurrency(self):
        verifier = self.oidc()
        valid = self.lab.issuer.token()
        verifier.verify(valid)
        try:
            self.lab.issuer.redirect = True
            with self.assertRaises(IdentityError):
                self.oidc().verify(valid)
        finally:
            self.lab.issuer.redirect = False
        now = int(time.time())
        unknown = jwt.encode({"iss": self.lab.issuer.url, "aud": "qascp-api", "sub": "same-subject",
                              "iat": now, "exp": now+300, "amr": ["mfa"]}, self.lab.issuer.key,
                             algorithm="RS256", headers={"kid": "unknown", "typ": "at+jwt"})
        verifier.last_refresh = float("-inf")
        self.lab.issuer.trickle = 0.2
        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                started = time.monotonic()
                pending = executor.submit(verifier.verify, unknown)
                time.sleep(0.3)
                cached_started = time.monotonic()
                self.assertEqual(verifier.verify(valid).subject, "same-subject")
                self.assertLess(time.monotonic()-cached_started, 0.5)
                with self.assertRaises(IdentityError):
                    pending.result(timeout=4)
                self.assertLess(time.monotonic()-started, 4)
            # Timed-out child is killed/reaped; no abandoned fetch worker remains.
            processes = subprocess.check_output(["ps", "-eo", "args"], text=True)
            self.assertNotIn("-I -m qascp.oidc_fetch "+self.lab.issuer.url, processes)
        finally:
            self.lab.issuer.trickle = 0

    def test_17_concurrent_revocation_cannot_commit_over_inflight_read(self):
        from qascp.identity import Identity
        tenancy = Tenancy(self.lab.connections)
        tenancy.open()
        # A real locked lookup retains the shared membership lock until commit.
        try:
            with psycopg.connect(self.lab.connections[TENANTS[0]], autocommit=True) as reader:
                with reader.transaction():
                    reader.execute("SELECT set_config('qascp.tenant_id',%s,true)", (TENANTS[0],))
                    reader.execute("SELECT * FROM qascp.lock_membership(%s,%s,%s)", (TENANTS[0], self.lab.issuer.url, "same-subject")).fetchone()
                    with psycopg.connect(self.lab.admin, autocommit=True) as revoker:
                        revoker.execute("SET lock_timeout='200ms'")
                        with self.assertRaises(psycopg.errors.LockNotAvailable):
                            revoker.execute("UPDATE qascp.membership SET active=false WHERE tenant_id=%s", (TENANTS[0],))
            self.admin("UPDATE qascp.membership SET active=false,authorization_version=authorization_version+1 WHERE tenant_id=%s", (TENANTS[0],))
            self.assertEqual(self.lab.request().status_code, 403)
        finally:
            self.admin("UPDATE qascp.membership SET active=true,authorization_version=authorization_version+1 WHERE tenant_id=%s", (TENANTS[0],))
            tenancy.close()

    def test_18_configuration_rejects_ambient_weak_ambiguous_and_cross_role_inputs(self):
        path = self.lab.folder/"config-negative.json"
        settings_env = {"QASCP_OIDC_ISSUER": self.lab.issuer.url, "QASCP_OIDC_AUDIENCE": "qascp-api",
                        "QASCP_OIDC_CA_FILE": str(self.lab.folder/"ca.crt"), "QASCP_TENANT_CONNECTIONS_FILE": str(path)}
        variants = [{TENANTS[0]: make_conninfo(self.lab.connections[TENANTS[0]], sslmode="require")},
                    {TENANTS[0]: make_conninfo(self.lab.connections[TENANTS[0]], options="-c search_path=public")},
                    {TENANTS[0]: self.lab.connections[TENANTS[1]]}, {}, {"invalid": self.lab.connections[TENANTS[0]]}]
        for value in variants:
            path.write_text(json.dumps(value))
            path.chmod(0o600)
            with self.subTest(variant=list(value)), patch.dict(os.environ, settings_env, clear=True):
                with self.assertRaises(ValueError) as error:
                    Settings.load()
                for secret in self.lab.passwords:
                    self.assertNotIn(secret, str(error.exception))
        path.write_text(json.dumps(self.lab.connections))
        with patch.dict(os.environ, {**settings_env, "PGOPTIONS": "-c search_path=public"}, clear=True):
            with self.assertRaises(ValueError):
                Settings.load()
        with patch.dict(os.environ, settings_env, clear=True):
            self.assertEqual(len(Settings.load().tenants), 2)
        path.chmod(0o644)
        with patch.dict(os.environ, settings_env, clear=True):
            with self.assertRaises(ValueError):
                Settings.load()
        path.chmod(0o600)
        path.write_text('{"duplicate":"one","duplicate":"two"}')
        with patch.dict(os.environ, settings_env, clear=True):
            with self.assertRaises(ValueError):
                Settings.load()

    def test_19_failed_clean_migration_rolls_back_schema_and_ledger(self):
        import tempfile
        name = "qascp_rollback_"+uuid4().hex
        admin = make_conninfo(self.lab.admin, dbname=name)
        migrator = make_conninfo(self.lab.migrator, dbname=name)
        with psycopg.connect(self.lab.admin, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            conn.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(name)))
            conn.execute(sql.SQL("GRANT CONNECT,CREATE ON DATABASE {} TO qascp_migrator").format(sql.Identifier(name)))
        try:
            with psycopg.connect(admin) as conn:
                conn.execute("GRANT USAGE,CREATE ON SCHEMA public TO qascp_migrator")
            class Resources:
                def __init__(self, folder):
                    self.folder = folder

                def joinpath(self, name):
                    return self.folder
            with tempfile.TemporaryDirectory() as folder:
                migration = Path(folder)/"001_tenancy.sql"
                original = files("qascp").joinpath("migrations/001_tenancy.sql").read_text()
                migration.write_text(original+"\nSELECT 1/0;\n")
                with patch("qascp.migrate.files", return_value=Resources(Path(folder))):
                    with self.assertRaises(psycopg.errors.DivisionByZero):
                        migrate(migrator)
            with psycopg.connect(admin) as conn:
                self.assertIsNone(conn.execute("SELECT to_regnamespace('qascp')").fetchone()[0])
                self.assertIsNone(conn.execute("SELECT to_regclass('public.qascp_migrations')").fetchone()[0])
                self.assertIsNone(conn.execute("SELECT to_regclass('public.qascp_migration_audit')").fetchone()[0])
        finally:
            with psycopg.connect(self.lab.admin, autocommit=True) as conn:
                conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))

    def test_20_bootstrap_and_provisioning_audits_are_attributable_and_contract_valid(self):
        events = self.admin("SELECT to_jsonb(e) FROM qascp.operator_audit e ORDER BY tenant_id")
        schema = json.loads((ROOT/"contracts/qascp-2/audit-event.schema.json").read_text())
        self.assertEqual(len(events), 2)
        for index, (event,) in enumerate(events):
            jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(event)
            self.assertEqual(event["tenant_id"], TENANTS[index])
            self.assertEqual(event["actor_id"], "db:postgres")
            self.assertEqual(event["actor_type"], "workload")
            self.assertEqual(event["action"], "tenant.provision")
            self.assertEqual(event["outcome"], "succeeded")
        boot = self.admin("SELECT to_jsonb(e) FROM public.qascp_bootstrap_audit e")[0][0]
        schema = json.loads((ROOT/"contracts/p2/bootstrap-audit-0.1.schema.json").read_text())
        jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(boot)
        self.assertEqual(boot["event_id"], self.lab.bootstrap_receipt["event_id"])
        self.assertEqual(boot["correlation_id"], self.lab.bootstrap_receipt["correlation_id"])

    def test_21_provisioning_audit_failure_rolls_back_role_binding_profile_and_membership(self):
        tenant = str(uuid4())
        role = "qascp_t_"+tenant.replace("-", "")
        self.admin(sql.SQL("ALTER TABLE qascp.operator_audit ADD CONSTRAINT test_audit_unavailable CHECK(tenant_id <> {}) NOT VALID").format(sql.Literal(tenant)))
        try:
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.lab.operator.provision(self.lab.admin, tenant, secrets.token_urlsafe(32), "Synthetic failed provision",
                                            self.lab.issuer.url, "synthetic-failed", str(uuid4()))
            path = self.lab.folder/"operator-provision-negative.json"
            payload = {"admin_dsn": self.lab.admin, "tenant": {"tenant": tenant, "password": secrets.token_urlsafe(32),
                       "display_name": "Synthetic failed CLI provision", "issuer": self.lab.issuer.url,
                       "subject": "synthetic-failed", "actor": str(uuid4())}}
            path.write_text(json.dumps(payload))
            path.chmod(0o600)
            result = subprocess.run([sys.executable, "-I", str(ROOT/"scripts/p2_operator.py"), "provision"],
                                    env={**os.environ, "QASCP_OPERATOR_FILE": str(path)}, capture_output=True, text=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("QASCP_OPERATOR_RECEIPT=", result.stdout)
            self.assertNotIn(payload["tenant"]["password"], result.stdout+result.stderr)
            self.assertEqual(self.admin("SELECT count(*) FROM pg_roles WHERE rolname=%s", (role,))[0][0], 0)
            self.assertEqual(self.admin("SELECT count(*) FROM qascp_meta.role_tenant WHERE tenant_id=%s", (tenant,))[0][0], 0)
            for table in ("tenant_profile", "membership", "operator_audit"):
                self.assertEqual(self.admin(sql.SQL("SELECT count(*) FROM qascp.{} WHERE tenant_id=%s").format(sql.Identifier(table)), (tenant,))[0][0], 0)
        finally:
            self.admin("ALTER TABLE qascp.operator_audit DROP CONSTRAINT test_audit_unavailable")

    def test_22_bootstrap_audit_failure_rolls_back_roles_and_ledger_then_recovers(self):
        name = "qascp-bootstrap-"+uuid4().hex
        password = secrets.token_urlsafe(32)
        dbport = port()
        image = (ROOT/".p2-image.id").read_text().strip()
        dsn = make_conninfo(self.lab.admin, port=str(dbport), password=password)
        try:
            database_container(self.lab.folder, name, dbport, image, password)
            for attempt in range(80):
                try:
                    with psycopg.connect(dsn):
                        break
                except psycopg.OperationalError:
                    if attempt == 79:
                        raise RuntimeError("Isolated bootstrap database did not start") from None
                    time.sleep(0.25)
            original = self.lab.operator.append_bootstrap_event

            def unavailable_audit(conn, event_id, correlation):
                # Test-only real storage constraint failure at the audit write.
                conn.execute("ALTER TABLE public.qascp_bootstrap_audit ADD CONSTRAINT test_storage_unavailable CHECK(false)")
                return original(conn, event_id, correlation)

            with patch.object(self.lab.operator, "append_bootstrap_event", unavailable_audit):
                with self.assertRaises(psycopg.errors.CheckViolation):
                    self.lab.operator.bootstrap(dsn, secrets.token_urlsafe(32))
            with psycopg.connect(dsn) as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM pg_roles WHERE rolname IN ('qascp_owner','qascp_metadata','qascp_migrator')").fetchone()[0], 0)
                self.assertIsNone(conn.execute("SELECT to_regclass('public.qascp_bootstrap_audit')").fetchone()[0])
            path = self.lab.folder/"operator-bootstrap-positive.json"
            payload = {"admin_dsn": dsn, "migrator_password": secrets.token_urlsafe(32)}
            path.write_text(json.dumps(payload))
            path.chmod(0o600)
            result = subprocess.run([sys.executable, "-I", str(ROOT/"scripts/p2_operator.py"), "bootstrap"],
                                    env={**os.environ, "QASCP_OPERATOR_FILE": str(path)}, capture_output=True, text=True, timeout=10, check=True)
            self.assertNotIn(payload["migrator_password"], result.stdout+result.stderr)
            receipt = json.loads(result.stdout.strip().split("QASCP_OPERATOR_RECEIPT=")[1])
            with psycopg.connect(dsn) as conn:
                self.assertEqual(conn.execute("SELECT event_id::text FROM public.qascp_bootstrap_audit").fetchone()[0], receipt["event_id"])
        finally:
            subprocess.run(["docker", "rm", "--force", name], check=False, capture_output=True, timeout=20)

    def test_23_migration_and_noop_cli_are_attributable_audited_without_rewriting_version_event(self):
        original = self.admin("SELECT audit_event_id::text FROM public.qascp_migrations WHERE version='001_tenancy.sql'")[0][0]
        result = subprocess.run([sys.executable, "-I", "-c", "from qascp.migrate import main; main()"],
                                env={**os.environ, "QASCP_MIGRATION_DSN": self.lab.migrator}, capture_output=True, text=True, timeout=10, check=True)
        self.assertNotIn(self.lab.migrator, result.stdout+result.stderr)
        receipt = json.loads(result.stdout.strip().split("QASCP_MIGRATION_RECEIPT=")[1])
        self.assertEqual(receipt["applied_versions"], [])
        self.assertEqual(receipt["verified_versions"], sorted(p.name for p in files("qascp").joinpath("migrations").iterdir()))
        self.assertEqual(original, self.admin("SELECT audit_event_id::text FROM public.qascp_migrations WHERE version='001_tenancy.sql'")[0][0])
        events = self.admin("SELECT to_jsonb(e) FROM public.qascp_migration_audit e ORDER BY occurred_at")
        schema = json.loads((ROOT/"contracts/p2/migration-audit-0.1.schema.json").read_text())
        self.assertGreaterEqual(len(events), 2)
        for (event,) in events:
            jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(event)
            self.assertEqual(event["actor_id"], "db:qascp_migrator")
        self.assertEqual(events[-1][0]["audit_event_id"], receipt["audit_event_id"])
        self.assertEqual(events[-1][0]["payload_digest"], receipt["payload_digest"])

    def test_24_migration_audit_failure_rolls_back_security_ddl_and_version_then_recovers(self):
        import tempfile
        count = self.admin("SELECT count(*) FROM public.qascp_migration_audit")[0][0]
        self.admin("ALTER TABLE public.qascp_migration_audit ADD CONSTRAINT test_migration_audit_unavailable CHECK(action <> 'schema.migrate') NOT VALID")
        class Resources:
            def __init__(self, folder):
                self.folder = folder

            def joinpath(self, name):
                return self.folder
        try:
            with tempfile.TemporaryDirectory() as folder:
                for original in files("qascp").joinpath("migrations").iterdir():
                    (Path(folder)/original.name).write_bytes(original.read_bytes())
                (Path(folder)/"003_audit_fault_probe.sql").write_text("CREATE TABLE public.qascp_migration_probe(value integer); REVOKE ALL ON public.qascp_migration_probe FROM PUBLIC;")
                with patch("qascp.migrate.files", return_value=Resources(Path(folder))):
                    with self.assertRaises(psycopg.errors.CheckViolation):
                        migrate(self.lab.migrator)
            self.assertIsNone(self.admin("SELECT to_regclass('public.qascp_migration_probe')")[0][0])
            self.assertEqual(self.admin("SELECT count(*) FROM public.qascp_migrations WHERE version='003_audit_fault_probe.sql'")[0][0], 0)
            self.assertEqual(self.admin("SELECT count(*) FROM public.qascp_migration_audit")[0][0], count)
        finally:
            self.admin("ALTER TABLE public.qascp_migration_audit DROP CONSTRAINT test_migration_audit_unavailable")
        receipt = migrate(self.lab.migrator)
        self.assertEqual(self.admin("SELECT count(*) FROM public.qascp_migration_audit WHERE audit_event_id=%s", (receipt["audit_event_id"],))[0][0], 1)

    def test_99_liveness_and_invalid_auth_work_during_database_outage(self):
        subprocess.run(["docker", "pause", self.lab.name], check=True, capture_output=True, timeout=10)
        try:
            self.assertEqual(self.lab.client.get("/live").json(), {"status": "alive"})
            self.assertEqual(self.lab.request(token="invalid").status_code, 401)
            self.assertEqual(self.lab.request().status_code, 503)
        finally:
            subprocess.run(["docker", "unpause", self.lab.name], check=True, capture_output=True, timeout=10)
        self.assertEqual(self.lab.request().status_code, 200)


if __name__ == "__main__":
    unittest.main()
