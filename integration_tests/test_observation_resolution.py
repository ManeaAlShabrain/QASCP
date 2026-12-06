"""Installed human resolution HTTP API and real OIDC/TLS PostgreSQL boundaries."""
from concurrent.futures import ThreadPoolExecutor
from importlib.resources import files
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4
import jsonschema
import psycopg
from qascp.migrate import migrate
from support import ACTOR,Lab,ROOT,TENANTS

READER="44444444-4444-4444-8444-444444444444"
ASSET={"resource_kind":"asset","asset_kind":"application","display_name":"Same synthetic name","classification":"internal","criticality":"unknown"}
IDENTITY={"resource_kind":"identity","identity_kind":"service","issuer":"synthetic-directory","subject":"synthetic-user","display_name":"Same synthetic name","status":"unknown"}


class ObservationResolution(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lab=Lab.__new__(Lab);cls.addClassCleanup(cls.lab.close);cls.lab.__init__()
        for tenant in TENANTS:
            cls.lab.operator.authorize_inventory(cls.lab.admin,tenant,ACTOR)
        with psycopg.connect(cls.lab.admin) as conn:
            conn.execute("INSERT INTO qascp.membership VALUES(%s,%s,%s,'resolution-reader','user',true,1,ARRAY['tenancy:read'])",
                         (TENANTS[0],READER,cls.lab.issuer.url))
        cls.lab.operator.authorize_inventory(cls.lab.admin,TENANTS[0],READER)
        cls.contract=json.loads((ROOT/"contracts/p2/resolution-openapi-0.1.json").read_text())

    def headers(self,tenant=TENANTS[0],subject="same-subject",lab=None):
        lab=lab or self.lab
        return {"Authorization":"Bearer "+lab.issuer.token(sub=subject),"X-Tenant-ID":tenant}
    def admin(self,statement,params=(),lab=None):
        with psycopg.connect((lab or self.lab).admin) as conn:
            result=conn.execute(statement,params)
            return result.fetchall() if result.description else []
    def validate(self,value,name):
        schema={"$ref":"#/components/schemas/"+name,"components":self.contract["components"]}
        jsonschema.Draft202012Validator(schema,format_checker=jsonschema.FormatChecker()).validate(value)
    def create_resource(self,source,kind="asset",tenant=TENANTS[0],lab=None):
        lab=lab or self.lab
        response=lab.client.post(f"/api/v2/inventory/sources/{source}/resources",headers=self.headers(tenant,lab=lab),
                                 json={"schema_version":"0.1","source_record_id":str(uuid4()),"resource":ASSET if kind=="asset" else IDENTITY})
        self.assertEqual(response.status_code,201,response.text)
        return response.json()["resource_id"]
    def fixture(self,tenant=TENANTS[0],configure=True,lab=None,keys=None):
        lab=lab or self.lab
        connector,actor=str(uuid4()),str(uuid4());subject="resolution-"+actor
        lab.operator.register_connector(lab.admin,tenant,connector,actor,lab.issuer.url,subject,True,0)
        source=lab.client.post("/api/v2/inventory/sources",headers=self.headers(tenant,lab=lab),
                               json={"schema_version":"0.1","display_name":"Synthetic canonical namespace"})
        self.assertEqual(source.status_code,201,source.text);source=source.json()["source_id"]
        items=[]
        for kind,key in zip(("asset","identity"),keys or ("external-asset","external-identity")):
            items.append({"kind":kind,"source_id":key,"resource_id":self.create_resource(source,kind,tenant,lab)})
        if configure:
            lab.operator.authorize_resolution(lab.admin,tenant,connector,ACTOR,source,True,0)
        observation=self.intake(tenant,connector,subject,[{"kind":v["kind"],"source_id":v["source_id"]} for v in items],lab)
        return {"tenant":tenant,"connector":connector,"actor":actor,"subject":subject,"source":source,"observation":observation,"bindings":items}
    def intake(self,tenant,connector,subject,resources,lab=None):
        lab=lab or self.lab
        response=lab.client.post("/api/v2/observations",headers={"Authorization":"Bearer "+lab.issuer.token(sub=subject,amr=[]),"X-Tenant-ID":tenant},
                                 json={"schema_version":"1.0","connector_id":connector,"source_event_id":str(uuid4()),
                                       "observed_at":"2026-12-01T00:00:00Z","event_type":"login.failed","resources":resources})
        self.assertEqual(response.status_code,201,response.text)
        return response.json()["observation_id"]
    def request(self,fixture,writing=False,items=None,subject="same-subject",tenant=None,lab=None):
        lab=lab or self.lab
        path="/api/v2/observations/"+fixture["observation"]+"/resolution"
        headers=self.headers(tenant or fixture["tenant"],subject,lab)
        if writing:
            response=lab.client.post(path,headers=headers,json={"schema_version":"0.1","bindings":items if items is not None else fixture["bindings"]})
        else:
            response=lab.client.get(path,headers=headers)
        self.validate(response.json(),"Resolution" if response.status_code in (200,201) else "Error")
        self.assertEqual(response.headers["cache-control"],"no-store")
        return response
    def reader_access(self,f,permissions):
        prior=self.admin("SELECT version FROM qascp.inventory_acl WHERE tenant_id=%s AND source_id=%s AND actor_id=%s",(f["tenant"],f["source"],READER))
        response=self.lab.client.put(f"/api/v2/inventory/sources/{f['source']}/access/{READER}",headers=self.headers(),
                                     json={"schema_version":"0.1","expected_version":prior[0][0] if prior else 0,"permissions":permissions,"active":bool(permissions)})
        self.assertEqual(response.status_code,200,response.text)
    def counts(self):
        return [self.admin("SELECT count(*) FROM qascp."+name)[0][0] for name in
                ("canonical_source_map","observation_resolution","observation_resolution_link","resolution_audit")]

    def test_01_actual_binding_read_audit_and_pending_intake(self):
        f=self.fixture()
        response=self.request(f,True);self.assertEqual(response.status_code,201,response.text)
        result=response.json();self.assertEqual(result["binding_basis"],"authorized_manual_mapping")
        self.assertEqual(result["bindings"],f["bindings"])
        self.assertEqual(self.request(f).json()["resolution_id"],result["resolution_id"])
        self.assertEqual(self.admin("SELECT actor_id,actor_type,outcome FROM qascp.resolution_audit WHERE correlation_id=%s",(result["correlation_id"],)),[(ACTOR,"user","succeeded")])
        self.assertEqual(self.admin("SELECT projection_state FROM qascp.external_observation WHERE tenant_id=%s AND observation_id=%s",(f["tenant"],f["observation"])),[("pending",)])
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.graph_claim"),[(0,)])

    def test_02_concurrent_logical_replay_and_changed_target_conflict(self):
        f=self.fixture()
        with ThreadPoolExecutor(max_workers=2) as executor:
            replies=list(executor.map(lambda _:self.request(f,True),range(2)))
        self.assertEqual(sorted(r.status_code for r in replies),[200,201],[r.text for r in replies])
        replay=self.request(f,True,list(reversed(f["bindings"])));self.assertEqual(replay.status_code,200,replay.text)
        self.assertEqual(replay.json()["resolution_id"],replies[0].json()["resolution_id"])
        altered=[dict(v) for v in f["bindings"]];altered[0]["resource_id"]=self.create_resource(f["source"])
        self.assertEqual(self.request(f,True,altered).status_code,409)
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.observation_resolution WHERE tenant_id=%s AND observation_id=%s",(f["tenant"],f["observation"])),[(1,)])

    def test_03_partial_unknown_wrong_kind_and_unsupported_references_are_not_resolved(self):
        f=self.fixture();before=self.counts()[:3]
        self.assertEqual(self.request(f,True,f["bindings"][:1]).status_code,409)
        unknown=[dict(v) for v in f["bindings"]];unknown[0]["resource_id"]=str(uuid4())
        self.assertEqual(self.request(f,True,unknown).status_code,404)
        wrong=[dict(v) for v in f["bindings"]];wrong[0]["resource_id"]=wrong[1]["resource_id"]
        self.assertEqual(self.request(f,True,wrong).status_code,404)
        self.assertEqual(self.counts()[:3],before)
        observation=self.intake(f["tenant"],f["connector"],f["subject"],[{"kind":"finding","source_id":"unknown-finding"}])
        unsupported={**f,"observation":observation}
        self.assertEqual(self.request(unsupported,True).status_code,409)
        self.assertEqual(self.request(unsupported).status_code,409)
        self.assertEqual(self.counts()[:3],before)

    def test_04_namespace_grants_and_current_source_acl_are_independent(self):
        f=self.fixture();self.reader_access(f,["read","write"])
        self.assertEqual(self.request(f,subject="resolution-reader").status_code,404)
        self.lab.operator.authorize_resolution(self.lab.admin,f["tenant"],f["connector"],READER,f["source"],True,0)
        self.assertEqual(self.request(f,True,subject="resolution-reader").status_code,201)
        self.reader_access(f,["read"])
        denied=self.request(f,subject="resolution-reader");self.assertEqual(denied.status_code,404)
        self.assertNotIn("bindings",denied.json())
        self.reader_access(f,["read","write"])
        self.assertEqual(self.request(f,subject="resolution-reader").status_code,200)
        self.lab.operator.authorize_resolution(self.lab.admin,f["tenant"],f["connector"],READER,f["source"],False,1)
        self.assertEqual(self.request(f,True,subject="resolution-reader").status_code,404)
        self.assertEqual(self.request(f,subject="resolution-reader").status_code,404)

    def test_05_source_connector_registration_and_member_revocation_apply_to_replay(self):
        f=self.fixture();self.assertEqual(self.request(f,True).status_code,201)
        source=self.lab.client.put("/api/v2/inventory/sources/"+f["source"],headers=self.headers(),
                                    json={"schema_version":"0.1","expected_version":1,"display_name":"Synthetic source","active":False})
        self.assertEqual(source.status_code,200,source.text);self.assertEqual(self.request(f).status_code,404)
        source=self.lab.client.put("/api/v2/inventory/sources/"+f["source"],headers=self.headers(),
                                    json={"schema_version":"0.1","expected_version":2,"display_name":"Synthetic source","active":True})
        self.assertEqual(source.status_code,200,source.text);self.assertEqual(self.request(f).status_code,200)
        self.lab.operator.register_connector(self.lab.admin,f["tenant"],f["connector"],f["actor"],self.lab.issuer.url,f["subject"],False,1)
        self.assertEqual(self.request(f,True).status_code,404)
        self.lab.operator.register_connector(self.lab.admin,f["tenant"],f["connector"],f["actor"],self.lab.issuer.url,f["subject"],True,2)
        self.assertEqual(self.request(f).status_code,200)
        self.admin("UPDATE qascp.membership SET active=false,authorization_version=authorization_version+1 WHERE tenant_id=%s AND actor_id=%s",(f["tenant"],f["actor"]))
        self.assertEqual(self.request(f).status_code,404)

    def test_06_fixed_source_and_names_never_merge_or_authorize_other_sources(self):
        f=self.fixture();other=self.fixture()
        with self.assertRaises(ValueError):
            self.lab.operator.authorize_resolution(self.lab.admin,f["tenant"],f["connector"],ACTOR,other["source"],True,1)
        altered=[dict(v) for v in f["bindings"]];altered[0]["resource_id"]=other["bindings"][0]["resource_id"]
        self.assertEqual(self.request(f,True,altered).status_code,404)
        self.assertEqual(self.request(f,True).status_code,201)

    def test_07_namespace_mapping_reused_without_rebinding_between_observations(self):
        f=self.fixture();self.assertEqual(self.request(f,True).status_code,201)
        second=self.intake(f["tenant"],f["connector"],f["subject"],[{"kind":v["kind"],"source_id":v["source_id"]} for v in f["bindings"]])
        new={**f,"observation":second}
        altered=[dict(v) for v in f["bindings"]];altered[0]["resource_id"]=self.create_resource(f["source"])
        self.assertEqual(self.request(new,True,altered).status_code,409)
        self.assertEqual(self.request(new,True).status_code,201)
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.canonical_source_map WHERE tenant_id=%s AND connector_id=%s",(f["tenant"],f["connector"])),[(2,)])

    def test_08_tenant_role_reference_and_metadata_boundaries(self):
        first,second=self.fixture(),self.fixture(TENANTS[1])
        self.assertEqual(self.request(first,True).status_code,201);self.assertEqual(self.request(second,True).status_code,201)
        self.assertEqual(self.request(first,tenant=TENANTS[1]).status_code,404)
        altered=[dict(v) for v in first["bindings"]];altered[0]["resource_id"]=second["bindings"][0]["resource_id"]
        self.assertEqual(self.request(first,True,altered).status_code,404)
        with psycopg.connect(self.lab.connections[TENANTS[0]]) as conn:
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[1],))
            self.assertEqual(conn.execute("SELECT * FROM qascp.observation_resolution WHERE tenant_id=%s",(TENANTS[1],)).fetchall(),[])
        record=list(self.admin("SELECT * FROM qascp.canonical_source_map WHERE tenant_id=%s AND connector_id=%s ORDER BY kind",(first["tenant"],first["connector"]))[0])
        record[0],record[1],record[4]=TENANTS[1],second["connector"],second["source"]
        with psycopg.connect(self.lab.connections[TENANTS[1]]) as conn:
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[1],))
            # Use a fresh key to reach the same-tenant source/resource composite FK.
            record[3]=b"synthetic-foreign-reference"
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                conn.execute("INSERT INTO qascp.canonical_source_map VALUES(%s,%s,%s,%s,%s,%s)",record)
            conn.rollback()
        for statement in ("UPDATE qascp.canonical_source_map SET kind='asset'","DELETE FROM qascp.observation_resolution",
                          "TRUNCATE qascp.observation_resolution_link","SELECT * FROM qascp.resolution_audit",
                          "TRUNCATE qascp.resolution_audit","SELECT * FROM qascp.connector_resolution_acl"):
            with psycopg.connect(self.lab.connections[TENANTS[0]]) as conn:
                conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[0],))
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement)
                conn.rollback()
        with psycopg.connect(self.lab.admin) as conn:
            conn.execute("SET ROLE qascp_metadata")
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                conn.execute("SELECT * FROM qascp.observation_resolution")
            conn.rollback()

    def test_09_required_audit_and_partial_link_failure_roll_back_every_effect(self):
        f=self.fixture()
        for table,condition in (("resolution_audit","action<>'resolution.write'"),("observation_resolution_link","false")):
            before=self.counts();self.admin("ALTER TABLE qascp."+table+" ADD CONSTRAINT synthetic_resolution_failure CHECK("+condition+") NOT VALID")
            try:
                self.assertEqual(self.request(f,True).status_code,503)
                self.assertEqual(self.counts(),before)
            finally:
                self.admin("ALTER TABLE qascp."+table+" DROP CONSTRAINT synthetic_resolution_failure")
        unconfigured=self.fixture(configure=False)
        self.admin("ALTER TABLE qascp.resolution_audit ADD CONSTRAINT synthetic_grant_failure CHECK(action<>'resolution.authorize') NOT VALID")
        try:
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.lab.operator.authorize_resolution(self.lab.admin,unconfigured["tenant"],unconfigured["connector"],ACTOR,unconfigured["source"],True,0)
            self.assertEqual(self.admin("SELECT connector_id FROM qascp.connector_resolution_scope WHERE tenant_id=%s AND connector_id=%s",(unconfigured["tenant"],unconfigured["connector"])),[])
        finally:
            self.admin("ALTER TABLE qascp.resolution_audit DROP CONSTRAINT synthetic_grant_failure")

    def test_10_actual_operator_cli_and_mfa_parser_guards(self):
        f=self.fixture(configure=False)
        document={"admin_dsn":self.lab.admin,"resolution_authorization":{"tenant":f["tenant"],"connector":f["connector"],
                  "actor":ACTOR,"source":f["source"],"active":True,"expected_version":0}}
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"operator.json";path.write_text(json.dumps(document));path.chmod(0o600)
            result=subprocess.run([sys.executable,"-I",str(ROOT/"scripts/p2_operator.py"),"resolution-authorize"],
                                  env={**os.environ,"QASCP_OPERATOR_FILE":str(path)},capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn("QASCP_OPERATOR_RECEIPT=",result.stdout)
        path="/api/v2/observations/"+f["observation"]+"/resolution"
        token=self.lab.issuer.token(sub=f["subject"],amr=[])
        self.assertEqual(self.lab.client.get(path,headers={"Authorization":"Bearer "+token,"X-Tenant-ID":f["tenant"]}).status_code,401)
        for field in ("tenant_id","actor_id","projection_state","verified"):
            response=self.lab.client.post(path,headers=self.headers(),json={"schema_version":"0.1","bindings":f["bindings"],field:"forged"})
            self.assertEqual(response.status_code,422,response.text)
        response=self.lab.client.post(path,headers=self.headers(),params={"tenant_id":TENANTS[1]},json={"schema_version":"0.1","bindings":f["bindings"]})
        self.assertEqual(response.status_code,400)
        special=self.fixture(keys=("source\0\U0001f680","other\0"))
        self.assertEqual(self.request(special,True).status_code,201)
        self.assertEqual(self.request(special).json()["bindings"],special["bindings"])

    def test_11_current_read_holds_source_authority_until_commit(self):
        f=self.fixture();self.reader_access(f,["read","write"])
        self.lab.operator.authorize_resolution(self.lab.admin,f["tenant"],f["connector"],READER,f["source"],True,0)
        self.assertEqual(self.request(f,True).status_code,201)
        self.admin("CREATE FUNCTION qascp.synthetic_resolution_pause() RETURNS trigger LANGUAGE plpgsql AS $pause$ "
                   "BEGIN IF NEW.action='resolution.read' THEN PERFORM pg_advisory_xact_lock(51783217); END IF; RETURN NEW; END $pause$")
        self.admin("CREATE TRIGGER synthetic_resolution_pause BEFORE INSERT ON qascp.resolution_audit FOR EACH ROW EXECUTE FUNCTION qascp.synthetic_resolution_pause()")
        try:
            with psycopg.connect(self.lab.admin,autocommit=True) as blocker:
                blocker.execute("SELECT pg_advisory_lock(51783217)")
                try:
                    with ThreadPoolExecutor(max_workers=2) as executor:
                        read=executor.submit(self.request,f,subject="resolution-reader")
                        waiting=False
                        for _ in range(30):
                            waiting=bool(self.admin("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE 'INSERT INTO qascp.resolution_audit%%'")[0][0])
                            if waiting: break
                            time.sleep(0.01)
                        self.assertTrue(waiting)
                        revoke=executor.submit(self.reader_access,f,[])
                        blocked=False
                        for _ in range(30):
                            blocked=bool(self.admin("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE 'SELECT owner_actor_id%%'")[0][0])
                            if blocked: break
                            time.sleep(0.01)
                        self.assertTrue(blocked);self.assertFalse(revoke.done())
                        blocker.execute("SELECT pg_advisory_unlock(51783217)")
                        self.assertEqual(read.result(timeout=5).status_code,200);revoke.result(timeout=5)
                finally:
                    blocker.execute("SELECT pg_advisory_unlock(51783217)")
            self.assertEqual(self.request(f,subject="resolution-reader").status_code,404)
        finally:
            self.admin("DROP TRIGGER synthetic_resolution_pause ON qascp.resolution_audit")
            self.admin("DROP FUNCTION qascp.synthetic_resolution_pause()")

    def test_12_upgrade006_preserves_actual_intake_and_supports_new_resolution(self):
        lab=Lab.__new__(Lab);self.addCleanup(lab.close);lab.__init__(baseline_only=True)
        class Resources:
            def __init__(self,folder): self.folder=folder
            def joinpath(self,name): return self.folder
        with tempfile.TemporaryDirectory() as folder:
            for name in ("001_tenancy.sql","002_inventory.sql","003_graph_snapshots.sql","004_manual_graph.sql","005_manual_outbox.sql","006_connector_intake.sql"):
                Path(folder,name).write_bytes(files("qascp").joinpath("migrations/"+name).read_bytes())
            with patch("qascp.migrate.files",return_value=Resources(Path(folder))): migrate(lab.migrator)
        lab.operator.authorize_inventory(lab.admin,TENANTS[0],ACTOR)
        f=self.fixture(configure=False,lab=lab)
        tables=("membership","external_observation","observation_outbox","intake_audit","resource_registry","source_binding")
        with psycopg.connect(lab.admin) as conn:
            before={name:conn.execute("SELECT * FROM qascp."+name+" ORDER BY 1,2").fetchall() for name in tables}
            history=conn.execute("SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version").fetchall()
        self.assertEqual(migrate(lab.migrator)["applied_versions"],["007_observation_resolution.sql","008_event_materialization.sql","009_event_projection.sql"])
        with psycopg.connect(lab.admin) as conn:
            for name in tables: self.assertEqual(conn.execute("SELECT * FROM qascp."+name+" ORDER BY 1,2").fetchall(),before[name])
            self.assertEqual(conn.execute("SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version").fetchall()[:6],history)
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.observation_resolution").fetchone()[0],0)
        lab.operator.authorize_resolution(lab.admin,f["tenant"],f["connector"],ACTOR,f["source"],True,0)
        self.assertEqual(self.request(f,True,lab=lab).status_code,201)
        self.assertEqual(self.request(f,lab=lab).status_code,200)
        self.assertEqual(migrate(lab.migrator)["applied_versions"],[])

    def test_14_namespace_revoke_does_not_invert_acl_and_advisory_lock_order(self):
        f=self.fixture()
        with psycopg.connect(self.lab.admin) as blocker:
            blocker.execute("SELECT resource_id FROM qascp.resource_registry WHERE tenant_id=%s AND resource_id=%s FOR UPDATE",
                            (f["tenant"],f["bindings"][0]["resource_id"]))
            try:
                with ThreadPoolExecutor(max_workers=2) as executor:
                    request=executor.submit(self.request,f,True)
                    waiting=False
                    for _ in range(30):
                        waiting=bool(self.admin("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' "
                                                "AND query LIKE 'SELECT r.resource_id::text,r.resource_kind FROM qascp.resource_registry r%%'")[0][0])
                        if waiting: break
                        time.sleep(0.01)
                    self.assertTrue(waiting)
                    revoke=executor.submit(self.lab.operator.authorize_resolution,self.lab.admin,f["tenant"],f["connector"],ACTOR,f["source"],False,1)
                    blocked=False
                    for _ in range(30):
                        blocked=bool(self.admin("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' "
                                                "AND query LIKE 'SELECT version FROM qascp.connector_resolution_acl%%'")[0][0])
                        if blocked: break
                        time.sleep(0.01)
                    self.assertTrue(blocked);self.assertFalse(revoke.done())
                    blocker.commit()
                    self.assertEqual(request.result(timeout=5).status_code,201)
                    self.assertEqual(revoke.result(timeout=5)["version"],2)
            finally:
                blocker.rollback()
        self.assertEqual(self.request(f).status_code,404)

    def test_13_full_hundred_reference_binding_is_complete(self):
        f=self.fixture()
        refs=[{"kind":"asset","source_id":"explicit-alias-"+str(i)} for i in range(100)]
        observation=self.intake(f["tenant"],f["connector"],f["subject"],refs)
        items=[{**ref,"resource_id":f["bindings"][0]["resource_id"]} for ref in refs]
        full={**f,"observation":observation,"bindings":items}
        response=self.request(full,True);self.assertEqual(response.status_code,201,response.text)
        self.assertEqual(len(response.json()["bindings"]),100)
        self.assertEqual(len(self.request(full).json()["bindings"]),100)
