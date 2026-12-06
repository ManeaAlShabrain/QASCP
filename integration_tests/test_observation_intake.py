"""Installed connector HTTPS entry point, real issuer and TLS PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from importlib.resources import files
import hashlib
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

CONNECTOR="77777777-7777-4777-8777-777777777777"
ACTORS=("88888888-8888-4888-8888-888888888888","99999999-9999-4999-8999-999999999999")


class ObservationIntake(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lab=Lab.__new__(Lab);cls.addClassCleanup(cls.lab.close);cls.lab.__init__()
        for i,tenant in enumerate(TENANTS):
            cls.lab.operator.register_connector(cls.lab.admin,tenant,CONNECTOR,ACTORS[i],cls.lab.issuer.url,
                                                "connector-"+str(i),True,0)
        cls.openapi=json.loads((ROOT/"contracts/qascp-2/graph/openapi-0.2.json").read_text())

    def headers(self,index=0,**claims):
        return {"Authorization":"Bearer "+self.lab.issuer.token(sub="connector-"+str(index),amr=[],**claims),
                "X-Tenant-ID":TENANTS[index],"Content-Type":"application/json"}

    def value(self,key=None,connector=CONNECTOR):
        return {"schema_version":"1.0","connector_id":connector,"source_event_id":key or str(uuid4()),
                "observed_at":"2026-12-01T00:00:00.123456789+03:00","event_type":"login.failed",
                "resources":[{"kind":"identity","source_id":"unresolved-account"}]}

    def encode(self,value):
        return json.dumps(value,ensure_ascii=True,separators=(",",":")).encode()

    def post(self,raw,index=0,headers=None):
        response=self.lab.client.post("/api/v2/observations",headers=headers or self.headers(index),content=raw)
        name="Receipt" if response.status_code in (200,201) else "Error"
        schema=self.openapi["components"]["schemas"][name]
        jsonschema.Draft202012Validator(schema,format_checker=jsonschema.FormatChecker()).validate(response.json())
        self.assertEqual(response.headers["cache-control"],"no-store")
        return response

    def admin(self,sql,params=()):
        with psycopg.connect(self.lab.admin) as conn:
            result=conn.execute(sql,params)
            return result.fetchall() if result.description else []

    def test_01_actual_normalized_context_event_and_both_audits(self):
        raw=self.encode(self.value())
        response=self.post(raw);self.assertEqual(response.status_code,201,response.text)
        receipt=response.json();self.assertEqual(receipt["projection_state"],"pending")
        row=self.admin("SELECT payload_octets,normalized_text,actor_id::text FROM qascp.external_observation "
                       "WHERE tenant_id=%s AND observation_id=%s",(TENANTS[0],receipt["observation_id"]))[0]
        self.assertEqual(bytes(row[0]),raw);self.assertEqual(row[2],ACTORS[0])
        normalized=json.loads(row[1])
        schema=json.loads((ROOT/"contracts/qascp-2/normalized-observation.schema.json").read_text())
        trusted=json.loads((ROOT/"contracts/qascp-2/trusted-context.schema.json").read_text())
        schema["properties"]["trusted_context"]={"$ref":"#/$defs/Trusted"};schema["$defs"]={"Trusted":trusted}
        jsonschema.Draft202012Validator(schema,format_checker=jsonschema.FormatChecker()).validate(normalized)
        self.assertEqual(normalized["trusted_context"]["principal_type"],"connector")
        self.assertEqual(normalized["trusted_context"]["principal_id"],ACTORS[0])
        self.assertEqual(normalized["received_payload_digest"],hashlib.sha256(raw).hexdigest())
        self.assertEqual(normalized["observed_at"],self.value()["observed_at"])
        events=self.admin("SELECT document FROM qascp.observation_outbox_document WHERE tenant_id=%s "
                          "AND document->>'aggregate_id'=%s",(TENANTS[0],receipt["observation_id"]))
        self.assertEqual(len(events),1)
        event=events[0][0]
        jsonschema.Draft202012Validator(json.loads((ROOT/"contracts/qascp-2/outbox-event.schema.json").read_text()),
                                       format_checker=jsonschema.FormatChecker()).validate(event)
        self.assertEqual(event["payload_digest"],receipt["received_payload_digest"])
        self.assertEqual(event["producer_workload_id"],"db:qascp_t_"+TENANTS[0].replace("-",""))
        audits=self.admin("SELECT actor_type,action,outcome FROM qascp.intake_audit WHERE tenant_id=%s AND correlation_id=%s ORDER BY action",
                          (TENANTS[0],receipt["correlation_id"]))
        self.assertEqual(audits,[("connector","observation.accept","succeeded"),("workload","observation.enqueue","succeeded")])

    def test_02_exact_replay_conflict_and_concurrent_single_capture(self):
        raw=self.encode(self.value())
        with ThreadPoolExecutor(max_workers=2) as executor:
            responses=list(executor.map(lambda _:self.post(raw),range(2)))
        self.assertEqual(sorted(r.status_code for r in responses),[200,201],[r.text for r in responses])
        first=responses[0].json()
        replay=self.post(raw);self.assertEqual(replay.status_code,200,replay.text)
        self.assertEqual(replay.json()["observation_id"],first["observation_id"])
        self.assertEqual(replay.json()["received_at"],first["received_at"])
        self.assertEqual(self.post(raw+b" ").status_code,409)
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.observation_outbox WHERE tenant_id=%s AND observation_id=%s",
                                   (TENANTS[0],first["observation_id"])),[(1,)])
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.intake_audit WHERE tenant_id=%s AND action='observation.accept' "
                                   "AND resource_id=%s",(TENANTS[0],first["observation_id"])),[(1,)])

    def test_03_connector_and_tenant_binding_ignore_token_role_claims(self):
        raw=self.encode(self.value(key="same-across-tenants"))
        accepted=[self.post(raw,i) for i in range(2)]
        self.assertTrue(all(r.status_code==201 for r in accepted),[r.text for r in accepted])
        self.assertNotEqual(accepted[0].json()["observation_id"],accepted[1].json()["observation_id"])
        headers=self.headers(0);headers["X-Tenant-ID"]=TENANTS[1]
        self.assertEqual(self.post(raw,headers=headers).status_code,403)
        self.assertEqual(self.post(self.encode(self.value(connector=str(uuid4())))).status_code,403)
        headers={**self.headers(),"Authorization":"Bearer "+self.lab.issuer.token(sub="unknown-connector",amr=[],roles=["admin"],tenant_id=TENANTS[0])}
        before=self.admin("SELECT count(*) FROM qascp.intake_audit")
        self.assertEqual(self.post(raw,headers=headers).status_code,403)
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.intake_audit"),before)
        human={**self.headers(),"Authorization":"Bearer "+self.lab.issuer.token()}
        denied=self.post(raw,headers=human);self.assertEqual(denied.status_code,403)
        self.assertEqual(self.admin("SELECT actor_id,actor_type,outcome FROM qascp.intake_audit WHERE correlation_id=%s",
                                   (denied.json()["correlation_id"],)),[(ACTOR,"user","denied")])

    def test_04_non_mfa_connector_cannot_use_human_routes_and_expiry_is_strict(self):
        headers=self.headers()
        self.assertEqual(self.lab.client.get("/api/v2/tenancy/current",headers=headers).status_code,401)
        self.assertEqual(self.lab.client.get("/api/v2/inventory/sources",headers=headers).status_code,401)
        self.assertEqual(self.lab.client.get("/api/v2/graph/nodes/"+str(uuid4())+"/neighbors",headers=headers).status_code,401)
        now=int(datetime.now(timezone.utc).timestamp())
        expired=self.headers(exp=now-1,iat=now-60)
        self.assertEqual(self.post(self.encode(self.value()),headers=expired).status_code,401)
        head,payload,signature=headers["Authorization"][7:].split(".")
        signature=("A" if signature[0]!="A" else "B")+signature[1:]
        invalid={**headers,"Authorization":"Bearer "+head+"."+payload+"."+signature}
        self.assertEqual(self.post(self.encode(self.value()),headers=invalid).status_code,401)

    def test_05_registration_and_membership_revocation_apply_to_replay(self):
        actor,connector=str(uuid4()),str(uuid4());subject="revoke-"+actor
        self.lab.operator.register_connector(self.lab.admin,TENANTS[0],connector,actor,self.lab.issuer.url,subject,True,0)
        headers={**self.headers(),"Authorization":"Bearer "+self.lab.issuer.token(sub=subject,amr=[])}
        raw=self.encode(self.value(connector=connector));self.assertEqual(self.post(raw,headers=headers).status_code,201)
        self.lab.operator.register_connector(self.lab.admin,TENANTS[0],connector,actor,self.lab.issuer.url,subject,False,1)
        self.assertEqual(self.post(raw,headers=headers).status_code,403)
        self.lab.operator.register_connector(self.lab.admin,TENANTS[0],connector,actor,self.lab.issuer.url,subject,True,2)
        self.assertEqual(self.post(raw,headers=headers).status_code,200)
        self.admin("UPDATE qascp.membership SET active=false,authorization_version=authorization_version+1 WHERE tenant_id=%s AND actor_id=%s",(TENANTS[0],actor))
        self.assertEqual(self.post(raw,headers=headers).status_code,403)

    def test_06_escaped_nul_precision_chunked_and_unretrieved_evidence(self):
        value=self.value(key="source\0\U0001f680")
        value["resources"]=[{"kind":"finding","source_id":"opaque\0id"},{"kind":"ai_system","source_id":"unresolved"}]
        value["corrects_source_event_id"]="unresolved-prior"
        value["original_evidence_claim"]={"authorized_reference":"file:///unretrieved-synthetic-evidence","claimed_sha256":"a"*64}
        raw=self.encode(value)
        response=self.post(raw);self.assertEqual(response.status_code,201,response.text)
        normalized=json.loads(self.admin("SELECT normalized_text FROM qascp.external_observation WHERE tenant_id=%s AND observation_id=%s",
                                         (TENANTS[0],response.json()["observation_id"]))[0][0])
        self.assertEqual(normalized["original_evidence_status"],"unavailable")
        self.assertEqual(normalized["source_event_id"],value["source_event_id"])
        self.assertEqual(normalized["resources"],value["resources"])
        chunked=self.lab.client.post("/api/v2/observations",headers=self.headers(),content=iter((raw[:20],raw[20:])))
        self.assertEqual(chunked.status_code,200,chunked.text)
        self.assertEqual(chunked.json()["received_payload_digest"],hashlib.sha256(raw).hexdigest())

    def test_07_bad_schema_authority_and_entity_bounds(self):
        for field in ("tenant_id","trusted_context","received_payload_digest","original_evidence_status"):
            value=self.value();value[field]="forged"
            self.assertEqual(self.post(self.encode(value)).status_code,422)
        raw=self.encode(self.value())
        self.assertEqual(self.post(raw[:-1]+b',"event_type":"duplicate"}').status_code,422)
        self.assertEqual(self.post(b" "*1048577).status_code,413)
        self.assertEqual(self.post(b"\xff").status_code,422)
        self.assertEqual(self.post(raw,headers={**self.headers(),"Content-Encoding":"gzip"}).status_code,400)
        self.assertEqual(self.post(raw,headers={**self.headers(),"Content-Type":'application/json;charset="utf-8"'}).status_code,201)
        response=self.lab.client.post("/api/v2/observations",headers=self.headers(),params={"tenant_id":TENANTS[1]},content=raw)
        self.assertEqual(response.status_code,400)

    def test_08_each_required_audit_and_capture_failure_rolls_back(self):
        def counts():
            return [self.admin("SELECT count(*) FROM qascp."+table)[0][0]
                    for table in ("external_observation","observation_outbox","intake_audit")]
        for table,check in (("observation_outbox","false"),("intake_audit","action<>'observation.enqueue'"),
                            ("intake_audit","action<>'observation.accept'")):
            before=counts();self.admin("ALTER TABLE qascp."+table+" ADD CONSTRAINT synthetic_intake_failure CHECK("+check+") NOT VALID")
            try:
                response=self.post(self.encode(self.value()));self.assertEqual(response.status_code,503,response.text)
                self.assertEqual(counts(),before)
            finally:
                self.admin("ALTER TABLE qascp."+table+" DROP CONSTRAINT synthetic_intake_failure")
        before=counts();self.admin("ALTER TABLE qascp.external_observation DISABLE TRIGGER capture_external_observation")
        try:
            self.assertEqual(self.post(self.encode(self.value())).status_code,503)
            self.assertEqual(counts(),before)
        finally:
            self.admin("ALTER TABLE qascp.external_observation ENABLE TRIGGER capture_external_observation")

    def test_09_operator_cli_stale_bindings_and_failed_audit(self):
        actor,connector=str(uuid4()),str(uuid4());subject="operator-"+actor
        command={"admin_dsn":self.lab.admin,"connector_registration":{"tenant":TENANTS[0],"connector":connector,"actor":actor,
                 "issuer":self.lab.issuer.url,"subject":subject,"active":True,"expected_version":0}}
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"operator.json";path.write_text(json.dumps(command));path.chmod(0o600)
            result=subprocess.run([sys.executable,"-I",str(ROOT/"scripts/p2_operator.py"),"connector-register"],
                                  env={**os.environ,"QASCP_OPERATOR_FILE":str(path)},capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn("QASCP_OPERATOR_RECEIPT=",result.stdout)
        with self.assertRaises(ValueError):
            self.lab.operator.register_connector(self.lab.admin,TENANTS[0],connector,actor,self.lab.issuer.url,subject,False,0)
        with self.assertRaises(ValueError):
            self.lab.operator.register_connector(self.lab.admin,TENANTS[0],str(uuid4()),ACTOR,self.lab.issuer.url,"same-subject",True,0)
        foreign_actor=str(uuid4())
        with self.assertRaises(psycopg.errors.UniqueViolation):
            self.lab.operator.register_connector(self.lab.admin,TENANTS[1],str(uuid4()),foreign_actor,self.lab.issuer.url,subject,True,0)
        self.assertEqual(self.admin("SELECT actor_id FROM qascp.membership WHERE tenant_id=%s AND actor_id=%s",(TENANTS[1],foreign_actor)),[])
        self.admin("ALTER TABLE qascp.intake_audit ADD CONSTRAINT synthetic_operator_failure CHECK(action<>'connector.register') NOT VALID")
        failed_actor,failed_connector=str(uuid4()),str(uuid4())
        try:
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.lab.operator.register_connector(self.lab.admin,TENANTS[0],failed_connector,failed_actor,self.lab.issuer.url,"failed-"+failed_actor,True,0)
            self.assertEqual(self.admin("SELECT actor_id FROM qascp.membership WHERE tenant_id=%s AND actor_id=%s",(TENANTS[0],failed_actor)),[])
            self.assertEqual(self.admin("SELECT connector_id FROM qascp.connector_registration WHERE tenant_id=%s AND connector_id=%s",(TENANTS[0],failed_connector)),[])
        finally:
            self.admin("ALTER TABLE qascp.intake_audit DROP CONSTRAINT synthetic_operator_failure")

    def test_10_capacity_preserves_authorized_replay_and_denies_new_work(self):
        connector,actor=str(uuid4()),str(uuid4());subject="capacity-"+actor
        self.lab.operator.register_connector(self.lab.admin,TENANTS[0],connector,actor,self.lab.issuer.url,subject,True,0)
        headers={**self.headers(),"Authorization":"Bearer "+self.lab.issuer.token(sub=subject,amr=[])}
        first=None
        for i in range(100):
            raw=self.encode(self.value(key=str(i),connector=connector))
            response=self.post(raw,headers=headers);self.assertEqual(response.status_code,201,response.text)
            if i==0:
                first=raw
        self.assertEqual(self.post(first,headers=headers).status_code,200)
        self.assertEqual(self.post(first+b" ",headers=headers).status_code,409)
        self.assertEqual(self.post(self.encode(self.value(connector=connector)),headers=headers).status_code,429)
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.external_observation WHERE tenant_id=%s AND connector_id=%s",(TENANTS[0],connector)),[(100,)])

    def test_11_raw_database_roles_and_tenant_fk_boundaries(self):
        responses=[self.post(self.encode(self.value()),i) for i in range(2)]
        self.assertTrue(all(r.status_code==201 for r in responses))
        with psycopg.connect(self.lab.connections[TENANTS[0]]) as conn:
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[0],))
            self.assertEqual(conn.execute("SELECT observation_id FROM qascp.external_observation WHERE tenant_id=%s",(TENANTS[1],)).fetchall(),[])
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[1],))
            self.assertEqual(conn.execute("SELECT document FROM qascp.observation_outbox_document WHERE tenant_id=%s",(TENANTS[1],)).fetchall(),[])
        original=list(self.admin("SELECT * FROM qascp.observation_outbox WHERE tenant_id=%s AND observation_id=%s",
                                 (TENANTS[0],responses[0].json()["observation_id"]))[0])
        original[0],original[1]=TENANTS[1],str(uuid4())
        with psycopg.connect(self.lab.connections[TENANTS[1]]) as conn:
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[1],))
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                conn.execute("INSERT INTO qascp.observation_outbox VALUES("+",".join(["%s"]*7)+")",original)
            conn.rollback()
        for statement in ("UPDATE qascp.external_observation SET projection_state='pending'","DELETE FROM qascp.observation_outbox",
                          "TRUNCATE qascp.external_observation","SELECT * FROM qascp.intake_audit","TRUNCATE qascp.intake_audit",
                          "UPDATE qascp.connector_registration SET active=true"):
            with psycopg.connect(self.lab.connections[TENANTS[0]]) as conn:
                conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[0],))
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement)
                conn.rollback()
        with psycopg.connect(self.lab.admin) as conn:
            conn.execute("SET ROLE qascp_metadata")
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                conn.execute("SELECT * FROM qascp.external_observation")
            conn.rollback()

    def test_13_real_revocation_waits_for_the_authorized_intake_transaction(self):
        actor,connector=str(uuid4()),str(uuid4());subject="concurrent-revoke-"+actor
        self.lab.operator.register_connector(self.lab.admin,TENANTS[0],connector,actor,self.lab.issuer.url,subject,True,0)
        headers={**self.headers(),"Authorization":"Bearer "+self.lab.issuer.token(sub=subject,amr=[])}
        raw=self.encode(self.value(connector=connector))
        self.admin("CREATE FUNCTION qascp.synthetic_intake_pause() RETURNS trigger LANGUAGE plpgsql AS $pause$ "
                   "BEGIN IF NEW.action='observation.accept' THEN PERFORM pg_advisory_xact_lock(51783171); END IF; RETURN NEW; END $pause$")
        self.admin("CREATE TRIGGER synthetic_intake_pause BEFORE INSERT ON qascp.intake_audit "
                   "FOR EACH ROW EXECUTE FUNCTION qascp.synthetic_intake_pause()")
        try:
            with psycopg.connect(self.lab.admin,autocommit=True) as blocker:
                blocker.execute("SELECT pg_advisory_lock(51783171)")
                try:
                    with ThreadPoolExecutor(max_workers=2) as executor:
                        request=executor.submit(self.post,raw,headers=headers)
                        waiting=False
                        for _ in range(30):
                            waiting=bool(self.admin("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' "
                                                    "AND query LIKE 'INSERT INTO qascp.intake_audit%%'")[0][0])
                            if waiting:
                                break
                            time.sleep(0.01)
                        self.assertTrue(waiting)
                        revoke=executor.submit(self.lab.operator.register_connector,self.lab.admin,TENANTS[0],connector,actor,
                                                self.lab.issuer.url,subject,False,1)
                        blocked=False
                        for _ in range(30):
                            blocked=bool(self.admin("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' "
                                                    "AND query LIKE 'SELECT issuer,subject,actor_type%%'")[0][0])
                            if blocked:
                                break
                            time.sleep(0.01)
                        self.assertTrue(blocked);self.assertFalse(revoke.done())
                        blocker.execute("SELECT pg_advisory_unlock(51783171)")
                        self.assertEqual(request.result(timeout=5).status_code,201)
                        self.assertEqual(revoke.result(timeout=5)["authorization_version"],2)
                finally:
                    blocker.execute("SELECT pg_advisory_unlock(51783171)")
            self.assertEqual(self.post(raw,headers=headers).status_code,403)
        finally:
            self.admin("DROP TRIGGER synthetic_intake_pause ON qascp.intake_audit")
            self.admin("DROP FUNCTION qascp.synthetic_intake_pause()")

    def test_14_expiry_at_late_audit_rolls_back_actual_capture(self):
        now=int(datetime.now(timezone.utc).timestamp());expiry=now+2
        headers=self.headers(exp=expiry,iat=now)
        self.admin("CREATE SEQUENCE qascp.synthetic_expiry_probe")
        self.admin("CREATE FUNCTION qascp.synthetic_expiry_pause() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER "
                   "SET search_path=pg_catalog,pg_temp AS $expiry$ BEGIN IF NEW.action='observation.accept' THEN "
                   "PERFORM nextval('qascp.synthetic_expiry_probe'); PERFORM pg_sleep(GREATEST(0,"+str(expiry)+
                   "-EXTRACT(EPOCH FROM clock_timestamp())::double precision)+0.05); END IF; RETURN NEW; END $expiry$")
        self.admin("CREATE TRIGGER synthetic_expiry_pause BEFORE INSERT ON qascp.intake_audit "
                   "FOR EACH ROW EXECUTE FUNCTION qascp.synthetic_expiry_pause()")
        before=self.admin("SELECT count(*) FROM qascp.external_observation"),self.admin("SELECT count(*) FROM qascp.observation_outbox")
        try:
            response=self.post(self.encode(self.value()),headers=headers)
            self.assertEqual(response.status_code,401,response.text)
            self.assertTrue(self.admin("SELECT is_called FROM qascp.synthetic_expiry_probe")[0][0])
            self.assertEqual((self.admin("SELECT count(*) FROM qascp.external_observation"),
                              self.admin("SELECT count(*) FROM qascp.observation_outbox")),before)
        finally:
            self.admin("DROP TRIGGER synthetic_expiry_pause ON qascp.intake_audit")
            self.admin("DROP FUNCTION qascp.synthetic_expiry_pause()")
            self.admin("DROP SEQUENCE qascp.synthetic_expiry_probe")

    def test_15_duplicate_legacy_connector_identity_blocks_upgrade_without_data_loss(self):
        lab=Lab.__new__(Lab);self.addCleanup(lab.close);lab.__init__(baseline_only=True)
        class Resources:
            def __init__(self,folder):
                self.folder=folder
            def joinpath(self,name):
                return self.folder
        with tempfile.TemporaryDirectory() as folder:
            for name in ("001_tenancy.sql","002_inventory.sql","003_graph_snapshots.sql","004_manual_graph.sql","005_manual_outbox.sql"):
                Path(folder,name).write_bytes(files("qascp").joinpath("migrations/"+name).read_bytes())
            with patch("qascp.migrate.files",return_value=Resources(Path(folder))):
                migrate(lab.migrator)
        with psycopg.connect(lab.admin) as conn:
            for tenant in TENANTS:
                conn.execute("INSERT INTO qascp.membership VALUES(%s,%s,%s,'synthetic-legacy-duplicate','connector',true,1,ARRAY[]::text[])",
                             (tenant,str(uuid4()),lab.issuer.url))
            members=conn.execute("SELECT * FROM qascp.membership ORDER BY tenant_id,actor_id").fetchall()
            history=conn.execute("SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version").fetchall()
        with self.assertRaises(psycopg.errors.UniqueViolation):
            migrate(lab.migrator)
        with psycopg.connect(lab.admin) as conn:
            self.assertEqual(conn.execute("SELECT * FROM qascp.membership ORDER BY tenant_id,actor_id").fetchall(),members)
            self.assertEqual(conn.execute("SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version").fetchall(),history)
            self.assertIsNone(conn.execute("SELECT to_regclass('qascp.connector_registration')").fetchone()[0])
        self.assertEqual(lab.request().status_code,200)

    def test_12_upgrade005_preserves_existing_membership_and_manual_data(self):
        lab=Lab.__new__(Lab);self.addCleanup(lab.close);lab.__init__(baseline_only=True)
        class Resources:
            def __init__(self,folder):
                self.folder=folder
            def joinpath(self,name):
                return self.folder
        with tempfile.TemporaryDirectory() as folder:
            for name in ("001_tenancy.sql","002_inventory.sql","003_graph_snapshots.sql","004_manual_graph.sql","005_manual_outbox.sql"):
                Path(folder,name).write_bytes(files("qascp").joinpath("migrations/"+name).read_bytes())
            with patch("qascp.migrate.files",return_value=Resources(Path(folder))):
                migrate(lab.migrator)
        lab.operator.authorize_inventory(lab.admin,TENANTS[0],ACTOR)
        lab.operator.authorize_graph(lab.admin,TENANTS[0],ACTOR,write=True)
        headers={"Authorization":"Bearer "+lab.issuer.token(),"X-Tenant-ID":TENANTS[0]}
        source=lab.client.post("/api/v2/inventory/sources",headers=headers,json={"schema_version":"0.1","display_name":"Synthetic005"})
        self.assertEqual(source.status_code,201,source.text);source_id=source.json()["source_id"]
        values=({"resource_kind":"asset","asset_kind":"application","display_name":"Synthetic005app","classification":"internal","criticality":"unknown"},
                {"resource_kind":"identity","identity_kind":"service","issuer":"synthetic-directory","subject":"synthetic005","display_name":"Synthetic005identity","status":"unknown"})
        endpoints=[]
        for value in values:
            response=lab.client.post(f"/api/v2/inventory/sources/{source_id}/resources",headers=headers,
                                     json={"schema_version":"0.1","source_record_id":str(uuid4()),"resource":value})
            self.assertEqual(response.status_code,201,response.text);endpoints.append(response.json()["resource_id"])
        stamp="2026-12-01T00:00:00Z"
        fact=lab.client.post("/api/v2/graph/manual-claims",headers=headers,json={"schema_version":"0.1","source_id":source_id,
            "source_claim_id":"pre006","source_resource_id":endpoints[0],"target_resource_id":endpoints[1],"relation":"runs_as",
            "confidence":0.7,"observed_at":stamp,"valid_from":stamp})
        self.assertEqual(fact.status_code,201,fact.text)
        tables=("membership","graph_manual_observation","graph_claim","graph_audit","outbox_event","outbox_audit")
        with psycopg.connect(lab.admin) as conn:
            before={table:conn.execute("SELECT * FROM qascp."+table+" ORDER BY 1,2").fetchall() for table in tables}
            history=conn.execute("SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version").fetchall()
        self.assertEqual(migrate(lab.migrator)["applied_versions"],["006_connector_intake.sql","007_observation_resolution.sql","008_event_materialization.sql","009_event_projection.sql"])
        with psycopg.connect(lab.admin) as conn:
            for table in tables:
                self.assertEqual(conn.execute("SELECT * FROM qascp."+table+" ORDER BY 1,2").fetchall(),before[table])
            self.assertEqual(conn.execute("SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version").fetchall()[:5],history)
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.external_observation").fetchone()[0],0)
        connector,actor=str(uuid4()),str(uuid4())
        lab.operator.register_connector(lab.admin,TENANTS[0],connector,actor,lab.issuer.url,"post006",True,0)
        response=lab.client.post("/api/v2/observations",headers={"Authorization":"Bearer "+lab.issuer.token(sub="post006",amr=[]),"X-Tenant-ID":TENANTS[0]},
                                 json=self.value(connector=connector))
        self.assertEqual(response.status_code,201,response.text)
        self.assertEqual(response.json()["projection_state"],"pending")
        self.assertEqual(migrate(lab.migrator)["applied_versions"],[])
