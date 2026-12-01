"""Real installed HTTPS/manual inventory, restricted SQL and upgrade evidence."""

from concurrent.futures import ThreadPoolExecutor
from importlib.resources import files
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import unittest
from uuid import uuid4

import jsonschema
import psycopg
from psycopg import sql

from qascp.inventory import Inventory
from qascp.database import Tenancy
from qascp.identity import Identity
from qascp.migrate import migrate
from support import ACTOR, Lab, ROOT, TENANTS


READER = "44444444-4444-4444-8444-444444444444"
ASSET = {"resource_kind": "asset", "asset_kind": "database", "display_name": "Synthetic banking database",
         "classification": "restricted", "criticality": "unknown"}
IDENTITY = {"resource_kind": "identity", "identity_kind": "service", "issuer": "synthetic-directory",
            "subject": "synthetic-service", "display_name": "Synthetic service identity", "status": "unknown"}


class InventoryIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lab = Lab.__new__(Lab)
        cls.addClassCleanup(cls.lab.close)
        cls.lab.__init__()
        for tenant in TENANTS:
            cls.lab.operator.authorize_inventory(cls.lab.admin, tenant, ACTOR)
        with psycopg.connect(cls.lab.admin) as conn:
            conn.execute("INSERT INTO qascp.membership VALUES (%s,%s,%s,'inventory-reader','user',true,1,ARRAY['tenancy:read','inventory:read'])",
                         (TENANTS[0], READER, cls.lab.issuer.url))
        cls.document = json.loads((ROOT/"contracts/p2/inventory-openapi-0.1.json").read_text())

    def admin(self, query, params=()):
        with psycopg.connect(self.lab.admin) as conn:
            result = conn.execute(query, params)
            return result.fetchall() if result.description else []

    def call(self, method, path, payload=None, tenant=TENANTS[0], subject="same-subject", **kwargs):
        headers = {"Authorization": "Bearer "+self.lab.issuer.token(sub=subject), "X-Tenant-ID": tenant}
        headers.update(kwargs.pop("headers", {}))
        if payload is not None:
            kwargs["json"] = payload
        return self.lab.client.request(method, "/api/v2/inventory"+path, headers=headers, **kwargs)

    def validate(self, value, name):
        root = {"$ref": "#/components/schemas/"+name, "components": self.document["components"]}
        jsonschema.Draft202012Validator(root, format_checker=jsonschema.FormatChecker()).validate(value)

    def source(self, tenant=TENANTS[0]):
        response = self.call("POST", "/sources", {"schema_version": "0.1", "display_name": "مصدر اختبار اصطناعي"}, tenant=tenant)
        self.assertEqual(response.status_code, 201, response.text)
        self.validate(response.json(), "SourceResponse")
        return response.json()["source_id"]

    def create(self, source, key="same-id", value=None, tenant=TENANTS[0]):
        response = self.call("POST", f"/sources/{source}/resources",
                             {"schema_version": "0.1", "source_record_id": key, "resource": value or ASSET}, tenant=tenant)
        self.assertEqual(response.status_code, 201, response.text)
        self.validate(response.json(), "ResourceResponse")
        return response.json()

    def test_01_two_tenants_and_sources_never_merge_names_or_external_keys(self):
        sources = [self.source(), self.source(), self.source(TENANTS[1])]
        results = [self.create(sources[0]), self.create(sources[1]), self.create(sources[2], tenant=TENANTS[1])]
        self.assertEqual(len({r["resource_id"] for r in results}), 3)
        self.assertEqual({r["source_record_id"] for r in results}, {"same-id"})
        for item, tenant in zip(results, (TENANTS[0], TENANTS[0], TENANTS[1])):
            got = self.call("GET", "/resources/"+item["resource_id"], tenant=tenant)
            self.assertEqual(got.status_code, 200)
            self.validate(got.json(), "ResourceResponse")
            self.assertEqual(got.json()["resource"], ASSET)
        denied = self.call("GET", "/resources/"+results[2]["resource_id"])
        absent = self.call("GET", "/resources/"+str(uuid4()))
        self.assertEqual((denied.status_code, denied.json()["error"]), (absent.status_code, absent.json()["error"]))

    def test_02_duplicate_key_conflicts_with_one_effect_and_denied_audit(self):
        source = self.source()
        self.create(source)
        result = self.call("POST", f"/sources/{source}/resources", {"schema_version": "0.1", "source_record_id": "same-id", "resource": IDENTITY})
        self.assertEqual(result.status_code, 409)
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.source_binding WHERE tenant_id=%s AND source_id=%s", (TENANTS[0], source))[0][0], 1)
        audit = self.admin("SELECT outcome,action FROM qascp.inventory_audit WHERE correlation_id=%s", (result.json()["correlation_id"],))
        self.assertEqual(audit, [("denied", "inventory.resource.create")])

    def test_03_identity_metadata_does_not_grant_login_and_cannot_rebind(self):
        source = self.source()
        item = self.create(source, value={**IDENTITY, "identity_kind": "human", "issuer": self.lab.issuer.url, "subject": "unregistered-human"})
        self.assertEqual(self.call("GET", "/sources", subject="unregistered-human").status_code, 403)
        changed = {**item["resource"], "subject": "replacement"}
        response = self.call("PUT", "/resources/"+item["resource_id"], {"schema_version": "0.1", "expected_version": 1, "resource": changed})
        self.assertEqual(response.status_code, 409)
        changed = {**item["resource"], "status": "disabled", "display_name": "هوية اختبار موقوفة"}
        response = self.call("PUT", "/resources/"+item["resource_id"], {"schema_version": "0.1", "expected_version": 1, "resource": changed})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["version"], 2)

    def test_04_concurrent_expected_version_has_one_success_and_one_conflict(self):
        item = self.create(self.source())
        def change(index):
            return self.call("PUT", "/resources/"+item["resource_id"], {"schema_version": "0.1", "expected_version": 1,
                             "resource": {**ASSET, "display_name": "Synthetic update "+str(index)}})
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(change, (1, 2)))
        self.assertEqual(sorted(r.status_code for r in results), [200, 409], [r.text for r in results])
        self.assertEqual(self.call("GET", "/resources/"+item["resource_id"]).json()["version"], 2)

    def test_05_source_acl_grant_revoke_owner_and_membership_boundaries(self):
        source = self.source()
        item = self.create(source)
        self.assertEqual(self.call("GET", "/resources/"+item["resource_id"], subject="inventory-reader").status_code, 404)
        grant = {"schema_version": "0.1", "expected_version": 0, "permissions": ["read"], "active": True}
        response = self.call("PUT", f"/sources/{source}/access/{READER}", grant)
        self.assertEqual(response.status_code, 200, response.text)
        self.validate(response.json(), "AccessResponse")
        self.assertEqual(self.call("GET", "/resources/"+item["resource_id"], subject="inventory-reader").status_code, 200)
        self.assertEqual(self.call("POST", f"/sources/{source}/resources", {"schema_version": "0.1", "source_record_id": "forbidden", "resource": ASSET}, subject="inventory-reader").status_code, 403)
        grant.update(expected_version=1, permissions=[], active=False)
        self.assertEqual(self.call("PUT", f"/sources/{source}/access/{READER}", grant).status_code, 200)
        self.assertEqual(self.call("GET", "/resources/"+item["resource_id"], subject="inventory-reader").status_code, 404)
        self.assertEqual(self.call("PUT", f"/sources/{source}/access/{ACTOR}", grant).status_code, 409)
        other_source = self.source(TENANTS[1])
        self.assertEqual(self.call("PUT", f"/sources/{other_source}/access/{READER}", {**grant, "expected_version": 0}, tenant=TENANTS[1]).status_code, 404)

    def test_06_source_disable_blocks_writes_without_erasing_authorized_metadata(self):
        source = self.source()
        item = self.create(source)
        disabled = {"schema_version": "0.1", "expected_version": 1, "display_name": "Synthetic disabled source", "active": False}
        response = self.call("PUT", "/sources/"+source, disabled)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.call("GET", "/resources/"+item["resource_id"]).status_code, 200)
        self.assertEqual(self.call("POST", f"/sources/{source}/resources", {"schema_version": "0.1", "source_record_id": "new", "resource": ASSET}).status_code, 409)

    def test_07_input_contract_rejections_and_payload_bound(self):
        source = self.source()
        valid = {"schema_version": "0.1", "source_record_id": "valid", "resource": ASSET}
        cases = [{**valid, "tenant_id": TENANTS[1]}, {**valid, "connector_id": str(uuid4())},
                 {**valid, "resource": {**ASSET, "password": "synthetic-forbidden-field"}},
                 {**valid, "resource": {**ASSET, "criticality": "safe"}}, {**valid, "source_record_id": "bad key"},
                 {**valid, "resource": {**ASSET, "display_name": "bad\nname"}},
                 {**valid, "resource": {**ASSET, "resource_kind": "finding"}}]
        for value in cases:
            self.assertEqual(self.call("POST", f"/sources/{source}/resources", value).status_code, 400)
        self.assertEqual(self.call("PUT", "/resources/"+str(uuid4()), {"schema_version": "0.1", "expected_version": True, "resource": ASSET}).status_code, 400)
        headers = {"Authorization": "Bearer "+self.lab.issuer.token(), "X-Tenant-ID": TENANTS[0], "Content-Type": "application/json"}
        raw = b'{"schema_version":"0.1","schema_version":"0.1","display_name":"duplicate"}'
        self.assertEqual(self.lab.client.post("/api/v2/inventory/sources", content=raw, headers=headers).status_code, 400)
        self.assertEqual(self.lab.client.post("/api/v2/inventory/sources", content=b"x"*16385, headers=headers).status_code, 413)

    def test_08_authorized_keyset_pages_are_bounded_without_totals(self):
        source = self.source()
        ids = {self.create(source, key="page-"+str(i))["resource_id"] for i in range(4)}
        seen, after = [], None
        while True:
            params = {"limit": "2"}
            if after:
                params["after"] = after
            response = self.call("GET", f"/sources/{source}/resources", params=params)
            self.assertEqual(response.status_code, 200, response.text)
            page = response.json()
            self.validate(page, "ResourcesPage")
            self.assertNotIn("total", page)
            self.assertLessEqual(len(page["items"]), 2)
            seen.extend(i["resource_id"] for i in page["items"])
            after = page["next_after"]
            if not after:
                break
        self.assertEqual(set(seen), ids)
        self.assertEqual(len(seen), len(ids))
        self.assertEqual(self.call("GET", f"/sources/{source}/resources", params={"limit": "51"}).status_code, 400)
        self.assertEqual(self.call("GET", f"/sources/{source}/resources", subject="inventory-reader").status_code, 404)
        result = self.call("GET", "/sources", params={"limit": "1"})
        self.validate(result.json(), "SourcesPage")
        self.assertEqual(len(result.json()["items"]), 1)

    def test_09_sql_context_fk_registry_immutability_and_restricted_audit(self):
        source = self.source()
        item = self.create(source)
        with psycopg.connect(self.lab.connections[TENANTS[0]], autocommit=True) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.resource_registry").fetchone()[0], 0)
            with conn.transaction():
                conn.execute("SELECT set_config('qascp.tenant_id',%s,true)", (TENANTS[1],))
                self.assertEqual(conn.execute("SELECT count(*) FROM qascp.resource_registry").fetchone()[0], 0)
            for query in ("SELECT * FROM qascp.inventory_audit", "DELETE FROM qascp.resource_registry", "TRUNCATE qascp.inventory_audit"):
                with self.assertRaises(psycopg.Error):
                    conn.execute(query)
            with self.assertRaises(psycopg.errors.CheckViolation):
                with conn.transaction():
                    conn.execute("SELECT set_config('qascp.tenant_id',%s,true)", (TENANTS[0],))
                    conn.execute("INSERT INTO qascp.resource_registry VALUES (%s,%s,'asset',1)", (TENANTS[0], str(uuid4())))
            with self.assertRaises(psycopg.errors.CheckViolation):
                with conn.transaction():
                    conn.execute("SELECT set_config('qascp.tenant_id',%s,true)", (TENANTS[0],))
                    conn.execute("UPDATE qascp.source_binding SET source_record_id='replacement' WHERE tenant_id=%s AND resource_id=%s", (TENANTS[0], item["resource_id"]))
            with self.assertRaises(psycopg.Error):
                with conn.transaction():
                    conn.execute("SELECT set_config('qascp.tenant_id',%s,true)", (TENANTS[0],))
                    conn.execute("INSERT INTO qascp.source_binding VALUES (%s,%s,'cross',%s,'asset')", (TENANTS[1], source, str(uuid4())))

    def test_10_audit_failure_rolls_back_resource_and_access_grant(self):
        source = self.source()
        self.admin("ALTER TABLE qascp.inventory_audit ADD CONSTRAINT inventory_audit_unavailable CHECK(action NOT IN ('inventory.resource.create','inventory.access.update')) NOT VALID")
        try:
            response = self.call("POST", f"/sources/{source}/resources", {"schema_version": "0.1", "source_record_id": "must-rollback", "resource": ASSET})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(self.admin("SELECT count(*) FROM qascp.source_binding WHERE tenant_id=%s AND source_id=%s", (TENANTS[0], source))[0][0], 0)
            response = self.call("PUT", f"/sources/{source}/access/{READER}", {"schema_version": "0.1", "expected_version": 0, "permissions": ["read"], "active": True})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(self.admin("SELECT count(*) FROM qascp.inventory_acl WHERE tenant_id=%s AND source_id=%s AND actor_id=%s", (TENANTS[0], source, READER))[0][0], 0)
        finally:
            self.admin("ALTER TABLE qascp.inventory_audit DROP CONSTRAINT inventory_audit_unavailable")
        self.create(source, key="after-recovery")

    def test_11_operator_authorization_is_explicit_audited_and_atomic(self):
        path = self.lab.folder/"inventory-operator.json"
        path.write_text(json.dumps({"admin_dsn": self.lab.admin, "inventory_authorization": {"tenant": TENANTS[0], "actor": ACTOR}}))
        path.chmod(0o600)
        before = self.admin("SELECT authorization_version FROM qascp.membership WHERE tenant_id=%s AND actor_id=%s", (TENANTS[0], ACTOR))[0][0]
        result = subprocess.run([sys.executable, "-I", str(ROOT/"scripts/p2_operator.py"), "inventory-authorize"],
                                env={**os.environ, "QASCP_OPERATOR_FILE": str(path)}, capture_output=True, text=True, timeout=10, check=True)
        receipt = json.loads(result.stdout.strip().split("QASCP_OPERATOR_RECEIPT=")[1])
        self.assertEqual(receipt["authorization_version"], before)
        record = self.admin("SELECT jsonb_strip_nulls(to_jsonb(a)) FROM qascp.inventory_audit a WHERE audit_event_id=%s", (receipt["event_id"],))[0][0]
        schema = json.loads((ROOT/"contracts/qascp-2/audit-event.schema.json").read_text())
        jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(record)
        self.assertEqual(record["actor_id"], "db:postgres")
        self.assertEqual(record["actor_type"], "workload")
        self.admin("ALTER TABLE qascp.inventory_audit ADD CONSTRAINT operator_audit_unavailable CHECK(action<>'inventory.authorize') NOT VALID")
        try:
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.lab.operator.authorize_inventory(self.lab.admin, TENANTS[0], READER)
            self.assertEqual(self.admin("SELECT permissions FROM qascp.membership WHERE tenant_id=%s AND actor_id=%s", (TENANTS[0], READER))[0][0], ["tenancy:read", "inventory:read"])
        finally:
            self.admin("ALTER TABLE qascp.inventory_audit DROP CONSTRAINT operator_audit_unavailable")

    def test_12_absolute_operation_budget_discards_connection_without_partial_commit(self):
        source = self.source()
        created = []
        tenancy = Tenancy(self.lab.connections)
        tenancy.open()
        inventory = Inventory(tenancy)
        correlation = str(uuid4())
        def slow(conn, actor):
            item = inventory.create(conn, TENANTS[0], actor, source, {"source_record_id": "deadline-rollback", "resource": ASSET})
            created.append(item["resource_id"])
            for _ in range(70):
                conn.execute("SELECT pg_sleep(0.1)")
            return {"schema_version": "0.1"}
        started = time.monotonic()
        try:
            with self.assertRaises(Exception):
                inventory.run(TENANTS[0], Identity(self.lab.issuer.url, "same-subject"), "inventory:read", "inventory.sources.read",
                              "tenant", TENANTS[0], correlation, slow)
            self.assertLess(time.monotonic()-started, 7)
            self.assertEqual(self.admin("SELECT count(*) FROM qascp.inventory_audit WHERE correlation_id=%s", (correlation,))[0][0], 0)
            self.assertEqual(len(created), 1)
            for table in ("source_binding", "resource_registry", "asset_record"):
                self.assertEqual(self.admin(sql.SQL("SELECT count(*) FROM qascp.{} WHERE tenant_id=%s AND resource_id=%s").format(sql.Identifier(table)), (TENANTS[0], created[0]))[0][0], 0)
        finally:
            tenancy.close()

    def test_13_inventory_entry_authentication_and_selector_guards(self):
        url = "/api/v2/inventory/sources"
        self.assertEqual(self.lab.client.get(url).status_code, 401)
        token = self.lab.issuer.token(sub="inventory-reader", roles=["admin"], tenant_id=TENANTS[1])
        headers = {"Authorization": "Bearer "+token, "X-Tenant-ID": TENANTS[0]}
        self.assertEqual(self.lab.client.post(url, headers=headers, json={"schema_version": "0.1", "display_name": "Synthetic denied"}).status_code, 403)
        headers["X-Tenant-ID"] = "invalid"
        self.assertEqual(self.lab.client.get(url, headers=headers).status_code, 400)
        headers["X-Tenant-ID"] = TENANTS[0]
        self.assertEqual(self.lab.client.get(url, headers=headers, params={"tenant_id": TENANTS[1]}).status_code, 400)
        duplicates = [("Authorization", "Bearer "+token), ("X-Tenant-ID", TENANTS[0]), ("X-Tenant-ID", TENANTS[1])]
        self.assertEqual(self.lab.client.get(url, headers=duplicates).status_code, 400)

    def test_14_known_member_denials_are_attributable_and_audit_failure_is_closed(self):
        body = {"schema_version": "0.1", "display_name": "Synthetic denied source"}
        before = self.admin("SELECT count(*) FROM qascp.inventory_source")[0][0]
        response = self.call("POST", "/sources", body, subject="inventory-reader")
        self.assertEqual(response.status_code, 403)
        event = self.admin("SELECT actor_id,actor_type,outcome FROM qascp.inventory_audit WHERE correlation_id=%s", (response.json()["correlation_id"],))
        self.assertEqual(event, [(READER, "user", "denied")])
        for actor_type, active in (("user", False), ("workload", True), ("connector", True), ("system", True)):
            try:
                self.admin("UPDATE qascp.membership SET actor_type=%s,active=%s,authorization_version=authorization_version+1 WHERE tenant_id=%s AND actor_id=%s", (actor_type, active, TENANTS[0], ACTOR))
                response = self.call("POST", "/sources", body)
                self.assertEqual(response.status_code, 403)
                event = self.admin("SELECT actor_id,actor_type,outcome FROM qascp.inventory_audit WHERE correlation_id=%s", (response.json()["correlation_id"],))
                self.assertEqual(event, [(ACTOR, actor_type, "denied")])
            finally:
                self.admin("UPDATE qascp.membership SET actor_type='user',active=true,authorization_version=authorization_version+1 WHERE tenant_id=%s AND actor_id=%s", (TENANTS[0], ACTOR))
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.inventory_source")[0][0], before)
        self.admin("ALTER TABLE qascp.inventory_audit ADD CONSTRAINT denied_audit_unavailable CHECK(outcome<>'denied') NOT VALID")
        try:
            response = self.call("POST", "/sources", body, subject="inventory-reader")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(self.admin("SELECT count(*) FROM qascp.inventory_audit WHERE correlation_id=%s", (response.json()["correlation_id"],))[0][0], 0)
        finally:
            self.admin("ALTER TABLE qascp.inventory_audit DROP CONSTRAINT denied_audit_unavailable")

    def test_15_concurrent_source_and_acl_revocation_wait_for_actual_read_locks(self):
        for disable_source in (False, True):
            source = self.source()
            item = self.create(source)
            self.assertEqual(self.call("PUT", f"/sources/{source}/access/{READER}", {"schema_version": "0.1", "expected_version": 0, "permissions": ["read"], "active": True}).status_code, 200)
            with ThreadPoolExecutor(max_workers=1) as executor:
                with psycopg.connect(self.lab.connections[TENANTS[0]]) as conn:
                    conn.execute("SELECT set_config('qascp.tenant_id',%s,true)", (TENANTS[0],))
                    inventory = Inventory(None)
                    inventory.source(conn, TENANTS[0], source, READER)
                    if disable_source:
                        pending = executor.submit(self.call, "PUT", "/sources/"+source, {"schema_version": "0.1", "expected_version": 1, "display_name": "Synthetic concurrently disabled", "active": False})
                    else:
                        pending = executor.submit(self.call, "PUT", f"/sources/{source}/access/{READER}", {"schema_version": "0.1", "expected_version": 1, "permissions": [], "active": False})
                    observed = False
                    deadline = time.monotonic()+0.6
                    while time.monotonic()<deadline:
                        waiting = self.admin("SELECT count(*) FROM pg_stat_activity WHERE usename=%s AND wait_event_type='Lock' AND query LIKE '%%qascp.inventory_source%%'", ("qascp_t_"+TENANTS[0].replace("-", ""),))[0][0]
                        if waiting:
                            observed = True
                            break
                        time.sleep(0.02)
                    self.assertTrue(observed, "Real source mutation must wait for the held authorized read lock")
                    self.assertFalse(pending.done())
                self.assertEqual(pending.result(timeout=4).status_code, 200)
            if not disable_source:
                self.assertEqual(self.call("GET", "/resources/"+item["resource_id"], subject="inventory-reader").status_code, 404)

    def test_16_all_remaining_mutations_rollback_on_audit_constraint_failure(self):
        source = self.source()
        item = self.create(source)
        before_sources = self.admin("SELECT count(*) FROM qascp.inventory_source")[0][0]
        self.admin("ALTER TABLE qascp.inventory_audit ADD CONSTRAINT remaining_audit_unavailable CHECK(action NOT IN ('inventory.source.create','inventory.source.update','inventory.resource.update')) NOT VALID")
        try:
            self.assertEqual(self.call("POST", "/sources", {"schema_version": "0.1", "display_name": "Synthetic rollback source"}).status_code, 503)
            self.assertEqual(self.admin("SELECT count(*) FROM qascp.inventory_source")[0][0], before_sources)
            response = self.call("PUT", "/sources/"+source, {"schema_version": "0.1", "expected_version": 1, "display_name": "Synthetic forbidden update", "active": False})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(self.admin("SELECT active,version FROM qascp.inventory_source WHERE tenant_id=%s AND source_id=%s", (TENANTS[0], source)), [(True, 1)])
            response = self.call("PUT", "/resources/"+item["resource_id"], {"schema_version": "0.1", "expected_version": 1, "resource": {**ASSET, "display_name": "Synthetic rollback update"}})
            self.assertEqual(response.status_code, 503)
            got = self.call("GET", "/resources/"+item["resource_id"]).json()
            self.assertEqual(got["version"], 1)
            self.assertEqual(got["resource"], ASSET)
        finally:
            self.admin("ALTER TABLE qascp.inventory_audit DROP CONSTRAINT remaining_audit_unavailable")


class InventoryUpgrade(unittest.TestCase):
    def test_schema001_upgrade_preserves_existing_data_and_adds_no_implicit_permissions(self):
        lab = Lab.__new__(Lab)
        self.addCleanup(lab.close)
        lab.__init__(baseline_only=True)
        with psycopg.connect(lab.admin) as conn:
            before = conn.execute("SELECT tenant_id::text,actor_id::text,permissions,authorization_version FROM qascp.membership ORDER BY tenant_id").fetchall()
            original_event = conn.execute("SELECT audit_event_id FROM public.qascp_migrations WHERE version='001_tenancy.sql'").fetchone()[0]
        self.assertEqual(lab.request().status_code, 200)
        migrate(lab.migrator)
        with psycopg.connect(lab.admin) as conn:
            self.assertEqual(conn.execute("SELECT tenant_id::text,actor_id::text,permissions,authorization_version FROM qascp.membership ORDER BY tenant_id").fetchall(), before)
            self.assertEqual(conn.execute("SELECT audit_event_id FROM public.qascp_migrations WHERE version='001_tenancy.sql'").fetchone()[0], original_event)
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.resource_registry").fetchone()[0], 0)
            installed = sorted(p.name for p in files("qascp").joinpath("migrations").iterdir())
            self.assertEqual([r[0] for r in conn.execute("SELECT version FROM public.qascp_migrations ORDER BY version")], installed)
        headers = {"Authorization": "Bearer "+lab.issuer.token(), "X-Tenant-ID": TENANTS[0]}
        self.assertEqual(lab.client.get("/api/v2/inventory/sources", headers=headers).status_code, 403)
        lab.operator.authorize_inventory(lab.admin, TENANTS[0], ACTOR)
        response = lab.client.post("/api/v2/inventory/sources", headers=headers, json={"schema_version": "0.1", "display_name": "Synthetic upgraded source"})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(lab.request().status_code, 200)
