"""Installed HTTPS/OIDC/manual producer/PostgreSQL graph integration evidence."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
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
from qascp.graph_core import Node,Scope,Snapshot
from qascp.graph_snapshot_db import PostgresSnapshots
from support import ACTOR,Lab,ROOT,TENANTS

READER="44444444-4444-4444-8444-444444444444"
UNGRANTED="55555555-5555-4555-8555-555555555555"
NONHUMAN="66666666-6666-4666-8666-666666666666"
ASSET={"resource_kind":"asset","asset_kind":"database","display_name":"Synthetic banking asset",
       "classification":"restricted","criticality":"unknown"}
IDENTITY={"resource_kind":"identity","identity_kind":"service","issuer":"synthetic-directory",
          "subject":"synthetic-account","display_name":"Synthetic service account","status":"unknown"}

class ManualGraphHTTPS(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lab=Lab.__new__(Lab)
        cls.addClassCleanup(cls.lab.close)
        cls.lab.__init__()
        for tenant in TENANTS:
            cls.lab.operator.authorize_inventory(cls.lab.admin,tenant,ACTOR)
            cls.lab.operator.authorize_graph(cls.lab.admin,tenant,ACTOR,write=True)
        with psycopg.connect(cls.lab.admin) as conn:
            for actor,subject,kind,permissions in (
                    (READER,"graph-reader","user",["tenancy:read"]),
                    (UNGRANTED,"graph-ungranted","user",["tenancy:read"]),
                    (NONHUMAN,"graph-connector","connector",["graph:read","graph:write"])):
                conn.execute("INSERT INTO qascp.membership VALUES(%s,%s,%s,%s,%s,true,1,%s)",
                             (TENANTS[0],actor,cls.lab.issuer.url,subject,kind,permissions))
        cls.lab.operator.authorize_graph(cls.lab.admin,TENANTS[0],READER,write=True)
        cls.manual=json.loads((ROOT/"contracts/p2/manual-graph-openapi-0.1.json").read_text())
        cls.page_schema=json.loads((ROOT/"contracts/qascp-2/graph/neighborhood-page.schema.json").read_text())
    def headers(self,tenant=TENANTS[0],subject="same-subject"):
        return {"Authorization":"Bearer "+self.lab.issuer.token(sub=subject),"X-Tenant-ID":tenant}
    def admin(self,statement,params=()):
        with psycopg.connect(self.lab.admin) as conn:
            result=conn.execute(statement,params)
            return result.fetchall() if result.description else []
    def validate(self,value,name):
        schema={"$ref":"#/components/schemas/"+name,"components":self.manual["components"]}
        jsonschema.Draft202012Validator(schema,format_checker=jsonschema.FormatChecker()).validate(value)
    def source(self,tenant=TENANTS[0]):
        response=self.lab.client.post("/api/v2/inventory/sources",headers=self.headers(tenant),
                                      json={"schema_version":"0.1","display_name":"Synthetic graph source"})
        self.assertEqual(response.status_code,201,response.text)
        return response.json()["source_id"]
    def resource(self,source,identity=False,tenant=TENANTS[0]):
        response=self.lab.client.post(f"/api/v2/inventory/sources/{source}/resources",headers=self.headers(tenant),
                                     json={"schema_version":"0.1","source_record_id":str(uuid4()),
                                           "resource":IDENTITY if identity else ASSET})
        self.assertEqual(response.status_code,201,response.text)
        return response.json()["resource_id"]
    def command(self,source,left,right,relation="runs_as",key=None,**extra):
        now=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat().replace("+00:00","Z")
        value={"schema_version":"0.1","source_id":source,"source_claim_id":key or str(uuid4()),
               "source_resource_id":left,"target_resource_id":right,"relation":relation,"confidence":0.7,
               "observed_at":now,"valid_from":now,**extra}
        self.validate(value,"ManualClaim")
        return json.dumps(value,sort_keys=True,separators=(",",":")).encode()
    def post(self,raw,tenant=TENANTS[0],subject="same-subject"):
        return self.lab.client.post("/api/v2/graph/manual-claims",headers={**self.headers(tenant,subject),"Content-Type":"application/json"},content=raw)
    def claim(self,source,left,right,relation="runs_as",tenant=TENANTS[0],**extra):
        raw=self.command(source,left,right,relation,**extra)
        response=self.post(raw,tenant)
        self.assertEqual(response.status_code,201,response.text)
        self.validate(response.json(),"Receipt")
        return response.json(),raw
    def get(self,root,tenant=TENANTS[0],subject="same-subject",**params):
        response=self.lab.client.get(f"/api/v2/graph/nodes/{root}/neighbors",headers=self.headers(tenant,subject),params=params)
        if response.status_code==200:
            jsonschema.Draft202012Validator(self.page_schema,format_checker=jsonschema.FormatChecker()).validate(response.json())
            self.assertEqual(response.json()["snapshot"]["projection_state"],"unknown")
        else:
            self.validate(response.json(),"Error")
        self.assertEqual(response.headers["cache-control"],"no-store")
        return response
    def grant(self,source,permissions,actor=READER):
        rows=self.admin("SELECT version FROM qascp.inventory_acl WHERE tenant_id=%s AND source_id=%s AND actor_id=%s",(TENANTS[0],source,actor))
        response=self.lab.client.put(f"/api/v2/inventory/sources/{source}/access/{actor}",headers=self.headers(),
                                     json={"schema_version":"0.1","expected_version":rows[0][0] if rows else 0,
                                           "permissions":permissions,"active":bool(permissions)})
        self.assertEqual(response.status_code,200,response.text)
    def chain(self,tenant=TENANTS[0]):
        source=self.source(tenant)
        root=self.resource(source,tenant=tenant)
        middle=self.resource(source,identity=True,tenant=tenant)
        target=self.resource(source,tenant=tenant)
        first,_=self.claim(source,root,middle,tenant=tenant)
        second,_=self.claim(source,middle,target,"accesses",tenant=tenant,qualifier="entitlement")
        return source,root,middle,target,[first,second]

    def test_15_outbox_actual_document_provenance_and_workload_audit(self):
        source=self.source()
        left,right=self.resource(source),self.resource(source,identity=True)
        receipt,raw=self.claim(source,left,right)
        row=self.admin("SELECT e.event_id::text,d.document,e.original_audit_event_id::text "
                       "FROM qascp.outbox_event e JOIN qascp.outbox_document d USING(tenant_id,event_id) "
                       "WHERE e.tenant_id=%s AND e.aggregate_id=%s",(TENANTS[0],receipt["claim_id"]))[0]
        event_id,document,original_audit=row
        schema=json.loads((ROOT/"contracts/qascp-2/outbox-event.schema.json").read_text())
        jsonschema.Draft202012Validator(schema,format_checker=jsonschema.FormatChecker()).validate(document)
        self.assertEqual(document["payload_digest"],hashlib.sha256(raw).hexdigest())
        self.assertEqual(document["payload_reference"],"urn:qascp:manual-observation:"+receipt["observation_id"])
        self.assertEqual((document["aggregate_id"],document["aggregate_version"],document["event_type"]),
                         (receipt["claim_id"],1,"graph.manual.asserted"))
        workload="db:qascp_t_"+TENANTS[0].replace("-","")
        self.assertEqual(document["producer_workload_id"],workload)
        self.assertEqual(document["correlation_id"],receipt["correlation_id"])
        self.assertEqual(self.admin("SELECT actor_id,actor_type,action,outcome,correlation_id::text "
                                   "FROM qascp.graph_audit WHERE tenant_id=%s AND audit_event_id=%s",
                                   (TENANTS[0],original_audit)),
                         [(ACTOR,"user","graph.manual.assert","succeeded",receipt["correlation_id"])])
        self.assertEqual(self.admin("SELECT actor_id,actor_type,action,outcome,correlation_id::text "
                                   "FROM qascp.outbox_audit WHERE tenant_id=%s AND resource_id=%s",
                                   (TENANTS[0],event_id)),
                         [(workload,"workload","outbox.enqueue","succeeded",receipt["correlation_id"])])

    def test_16_outbox_concurrent_replay_and_conflict_create_one_event(self):
        source=self.source()
        left,right=self.resource(source),self.resource(source,identity=True)
        raw=self.command(source,left,right,key="outbox-concurrent")
        with ThreadPoolExecutor(max_workers=2) as executor:
            responses=list(executor.map(lambda _:self.post(raw),range(2)))
        self.assertEqual(sorted(r.status_code for r in responses),[200,201],[r.text for r in responses])
        claim=responses[0].json()["claim_id"]
        event=self.admin("SELECT event_id::text FROM qascp.outbox_event WHERE tenant_id=%s AND aggregate_id=%s",
                         (TENANTS[0],claim))
        self.assertEqual(len(event),1)
        self.assertEqual(self.post(raw).status_code,200)
        self.assertEqual(self.post(raw+b" ").status_code,409)
        self.assertEqual(self.admin("SELECT event_id::text FROM qascp.outbox_event WHERE tenant_id=%s AND aggregate_id=%s",
                                   (TENANTS[0],claim)),event)
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.outbox_audit WHERE tenant_id=%s AND resource_id=%s",
                                   (TENANTS[0],event[0][0])),[(1,)])

    def outbox_counts(self):
        tables=("graph_manual_observation","graph_claim","graph_audit","outbox_event","outbox_audit")
        return [self.admin("SELECT count(*) FROM qascp."+table)[0][0] for table in tables]+[
            self.admin("SELECT commit_position FROM qascp.graph_state WHERE tenant_id=%s",(TENANTS[0],))]

    def test_17_event_and_workload_audit_failures_abort_entire_assertion(self):
        source=self.source()
        left,right=self.resource(source),self.resource(source,identity=True)
        for table in ("outbox_event","outbox_audit"):
            with self.subTest(table=table):
                raw=self.command(source,left,right)
                before=self.outbox_counts()
                self.admin("ALTER TABLE qascp."+table+" ADD CONSTRAINT synthetic_outbox_failure CHECK(false) NOT VALID")
                try:
                    response=self.post(raw)
                    self.assertEqual(response.status_code,503,response.text)
                    self.validate(response.json(),"Error")
                    self.assertEqual(self.outbox_counts(),before)
                    self.assertNotIn("claim_id",response.json())
                finally:
                    self.admin("ALTER TABLE qascp."+table+" DROP CONSTRAINT synthetic_outbox_failure")

    def test_18_original_human_audit_failure_rolls_back_captured_event_and_workload_audit(self):
        source=self.source()
        left,right=self.resource(source),self.resource(source,identity=True)
        raw=self.command(source,left,right)
        before=self.outbox_counts()
        self.admin("ALTER TABLE qascp.graph_audit ADD CONSTRAINT synthetic_outbox_human_failure "
                   "CHECK(action<>'graph.manual.assert') NOT VALID")
        try:
            response=self.post(raw)
            self.assertEqual(response.status_code,503,response.text)
            self.assertEqual(self.outbox_counts(),before)
        finally:
            self.admin("ALTER TABLE qascp.graph_audit DROP CONSTRAINT synthetic_outbox_human_failure")

    def test_19_missing_capture_trigger_is_detected_before_success(self):
        source=self.source()
        left,right=self.resource(source),self.resource(source,identity=True)
        raw=self.command(source,left,right)
        before=self.outbox_counts()
        self.admin("ALTER TABLE qascp.graph_claim DISABLE TRIGGER capture_manual_outbox")
        try:
            response=self.post(raw)
            self.assertEqual(response.status_code,503,response.text)
            self.assertEqual(self.outbox_counts(),before)
        finally:
            self.admin("ALTER TABLE qascp.graph_claim ENABLE TRIGGER capture_manual_outbox")

    def test_20_outbox_raw_roles_view_composite_fk_and_metadata_isolation(self):
        receipts=[]
        for tenant in TENANTS:
            source=self.source(tenant)
            left,right=self.resource(source,tenant=tenant),self.resource(source,identity=True,tenant=tenant)
            receipts.append(self.claim(source,left,right,tenant=tenant,key="same-outbox-key")[0])
        with psycopg.connect(self.lab.connections[TENANTS[0]]) as conn:
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[0],))
            self.assertEqual(conn.execute("SELECT document FROM qascp.outbox_document WHERE tenant_id=%s",(TENANTS[1],)).fetchall(),[])
            self.assertEqual(conn.execute("SELECT aggregate_id::text FROM qascp.outbox_event WHERE tenant_id=%s AND aggregate_id=%s",
                                           (TENANTS[0],receipts[0]["claim_id"])).fetchall(),[(receipts[0]["claim_id"],)])
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[1],))
            self.assertEqual(conn.execute("SELECT document FROM qascp.outbox_document WHERE tenant_id=%s",(TENANTS[1],)).fetchall(),[])
        columns="tenant_id,event_id,schema_version,event_type,producer_workload_id,authorization_version,aggregate_type,aggregate_id,aggregate_version,observation_id,payload_digest,occurred_at,correlation_id,original_audit_event_id"
        original=list(self.admin("SELECT "+columns+" FROM qascp.outbox_event WHERE tenant_id=%s AND aggregate_id=%s",
                                 (TENANTS[0],receipts[0]["claim_id"]))[0])
        original[0],original[1]=TENANTS[1],str(uuid4())
        with psycopg.connect(self.lab.connections[TENANTS[1]]) as conn:
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[1],))
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                conn.execute("INSERT INTO qascp.outbox_event("+columns+") VALUES ("+",".join(["%s"]*14)+")",original)
            conn.rollback()
        for statement in ("UPDATE qascp.outbox_event SET aggregate_version=2",
                          "DELETE FROM qascp.outbox_event","TRUNCATE qascp.outbox_event",
                          "SELECT * FROM qascp.outbox_audit","UPDATE qascp.outbox_audit SET outcome='succeeded'",
                          "DELETE FROM qascp.outbox_audit","TRUNCATE qascp.outbox_audit"):
            with psycopg.connect(self.lab.connections[TENANTS[0]]) as conn:
                conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[0],))
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement)
                conn.rollback()
        with psycopg.connect(self.lab.admin) as conn:
            conn.execute("SET ROLE qascp_metadata")
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                conn.execute("SELECT document FROM qascp.outbox_document")
            conn.rollback()

    def test_21_upgrade004_preserves_prior_facts_and_replay_without_invented_events(self):
        lab=Lab.__new__(Lab)
        self.addCleanup(lab.close)
        lab.__init__(baseline_only=True)
        class Resources:
            def __init__(self,folder):
                self.folder=folder
            def joinpath(self,name):
                return self.folder
        with tempfile.TemporaryDirectory() as folder:
            for name in ("001_tenancy.sql","002_inventory.sql","003_graph_snapshots.sql","004_manual_graph.sql"):
                Path(folder,name).write_bytes(files("qascp").joinpath("migrations/"+name).read_bytes())
            with patch("qascp.migrate.files",return_value=Resources(Path(folder))):
                migrate(lab.migrator)
        lab.operator.authorize_inventory(lab.admin,TENANTS[0],ACTOR)
        lab.operator.authorize_graph(lab.admin,TENANTS[0],ACTOR,write=True)
        headers={"Authorization":"Bearer "+lab.issuer.token(),"X-Tenant-ID":TENANTS[0]}
        response=lab.client.post("/api/v2/inventory/sources",headers=headers,
                                 json={"schema_version":"0.1","display_name":"Synthetic pre005 source"})
        self.assertEqual(response.status_code,201,response.text)
        source=response.json()["source_id"]
        endpoints=[]
        for resource in (ASSET,IDENTITY):
            response=lab.client.post(f"/api/v2/inventory/sources/{source}/resources",headers=headers,
                                     json={"schema_version":"0.1","source_record_id":str(uuid4()),"resource":resource})
            self.assertEqual(response.status_code,201,response.text)
            endpoints.append(response.json()["resource_id"])
        raw=self.command(source,*endpoints,key="synthetic-prior004-fact")
        # The new producer refuses new facts against the old schema.
        denied=lab.client.post("/api/v2/graph/manual-claims",headers={**headers,"Content-Type":"application/json"},content=raw)
        self.assertEqual(denied.status_code,503,denied.text)
        with psycopg.connect(lab.admin) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.graph_claim").fetchone()[0],0)
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.graph_manual_observation").fetchone()[0],0)
        # Explicit prior-format fixture outside runtime, not proof of a prior HTTP execution.
        from qascp.graph_commands import manual_claim
        value=manual_claim(json.loads(raw))
        observation,claim,audit,correlation,generation=[str(uuid4()) for _ in range(5)]
        digest=hashlib.sha256(raw).hexdigest()
        with psycopg.connect(lab.admin) as conn:
            now=conn.execute("SELECT clock_timestamp()").fetchone()[0]
            conn.execute("INSERT INTO qascp.graph_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,"
                         "authorization_version,action,resource_type,resource_id,outcome,correlation_id,payload_digest) "
                         "VALUES(%s,%s,'1.0','db:'||session_user,'workload','synthetic-pre005-fixture',"
                         "'graph.manual.assert','graph_claim',%s,'succeeded',%s,%s)",
                         (TENANTS[0],audit,claim,correlation,digest))
            conn.execute("INSERT INTO qascp.graph_manual_observation VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                         (TENANTS[0],observation,source,ACTOR,value["source_claim_id"],value["observed_at"],now,digest,raw,audit))
            conn.execute("INSERT INTO qascp.graph_claim VALUES(%s,%s,%s,%s,%s,'asset',%s,'identity','runs_as',NULL,%s,%s,NULL,%s)",
                         (TENANTS[0],claim,source,observation,*endpoints,value["confidence"],value["valid_from"],now))
            conn.execute("INSERT INTO qascp.graph_state VALUES(%s,%s,1,%s)",(TENANTS[0],generation,audit))
        tables=("graph_manual_observation","graph_claim","graph_state","graph_audit","membership")
        with psycopg.connect(lab.admin) as conn:
            before={table:conn.execute("SELECT * FROM qascp."+table+" ORDER BY 1,2").fetchall() for table in tables}
            history=conn.execute("SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version").fetchall()
        self.assertEqual(migrate(lab.migrator)["applied_versions"],["005_manual_outbox.sql","006_connector_intake.sql","007_observation_resolution.sql","008_event_materialization.sql","009_event_projection.sql"])
        with psycopg.connect(lab.admin) as conn:
            for table in tables:
                self.assertEqual(conn.execute("SELECT * FROM qascp."+table+" ORDER BY 1,2").fetchall(),before[table])
            self.assertEqual(conn.execute("SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version").fetchall()[:4],history)
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.outbox_event").fetchone()[0],0)
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.outbox_audit").fetchone()[0],0)
        self.assertEqual(migrate(lab.migrator)["applied_versions"],[])
        replay=lab.client.post("/api/v2/graph/manual-claims",headers={**headers,"Content-Type":"application/json"},content=raw)
        self.assertEqual(replay.status_code,200,replay.text)
        self.assertEqual(replay.json()["claim_id"],claim)
        fresh_raw=self.command(source,*endpoints,key="actual-post005-request")
        fresh=lab.client.post("/api/v2/graph/manual-claims",headers={**headers,"Content-Type":"application/json"},content=fresh_raw)
        self.assertEqual(fresh.status_code,201,fresh.text)
        with psycopg.connect(lab.admin) as conn:
            self.assertEqual(conn.execute("SELECT aggregate_id::text FROM qascp.outbox_event").fetchall(),[(fresh.json()["claim_id"],)])
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.outbox_audit").fetchone()[0],1)
        page=lab.client.get("/api/v2/graph/nodes/"+endpoints[0]+"/neighbors",headers=headers)
        self.assertEqual(page.status_code,200,page.text)
        self.assertEqual({e["id"] for e in page.json()["edges"]},{claim,fresh.json()["claim_id"]})

    def test_01_producer_observation_audit_and_exact_signed_page_coverage(self):
        source,root,middle,target,receipts=self.chain()
        extra,raw=self.claim(source,middle,root,"owns")
        receipts.append(extra)
        cursor,seen=None,[]
        for _ in range(5):
            params={"depth":2,"limit":1}
            if cursor:
                params["cursor"]=cursor
            response=self.get(root,**params)
            self.assertEqual(response.status_code,200,response.text)
            page=response.json()
            nodes={n["id"] for n in page["nodes"]}
            self.assertIn(root,nodes)
            self.assertTrue(all({e["source_id"],e["target_id"]}<=nodes for e in page["edges"]))
            seen.extend(e["id"] for e in page["edges"])
            self.assertEqual(self.admin("SELECT actor_id,actor_type,outcome FROM qascp.graph_audit WHERE correlation_id=%s",
                                        (response.headers["x-correlation-id"],)),[(ACTOR,"user","succeeded")])
            cursor=page.get("next_cursor")
            if not cursor:
                break
        self.assertEqual(set(seen),{r["claim_id"] for r in receipts})
        self.assertEqual(len(seen),3)
        row=self.admin("SELECT payload_digest,payload_octets,actor_id::text FROM qascp.graph_manual_observation WHERE tenant_id=%s AND observation_id=%s",
                       (TENANTS[0],extra["observation_id"]))[0]
        self.assertEqual((row[0],bytes(row[1]),row[2]),(hashlib.sha256(raw).hexdigest(),raw,ACTOR))

    def test_02_octet_replay_conflict_and_reauthorization(self):
        source=self.source()
        root,middle=self.resource(source),self.resource(source,identity=True)
        receipt,raw=self.claim(source,root,middle,key="same-manual-key")
        replay=self.post(raw)
        self.assertEqual(replay.status_code,200,replay.text)
        self.assertTrue(replay.json()["replayed"])
        self.assertEqual(replay.json()["observation_id"],receipt["observation_id"])
        self.assertEqual(replay.json()["claim_id"],receipt["claim_id"])
        conflict=self.post(raw+b" ")
        self.assertEqual(conflict.status_code,409,conflict.text)
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.graph_manual_observation WHERE tenant_id=%s AND source_id=%s",(TENANTS[0],source)),[(1,)])
        self.assertEqual(self.admin("SELECT outcome,payload_digest FROM qascp.graph_audit WHERE correlation_id=%s",
                                   (conflict.json()["correlation_id"],)),[("denied",hashlib.sha256(raw+b" ").hexdigest())])
        self.grant(source,["read","write"])
        self.assertEqual(self.post(raw,subject="graph-reader").status_code,200)
        self.grant(source,["read"])
        denied=self.post(raw,subject="graph-reader")
        self.assertEqual(denied.status_code,404,denied.text)
        self.assertNotIn("observation_id",denied.json())

    def test_03_tenant_keys_endpoints_and_cursor_cannot_cross(self):
        chains=[self.chain(t) for t in TENANTS]
        matching=[self.claim(chains[i][0],chains[i][2],chains[i][1],"owns",tenant=tenant,key="same-external-key")[0]
                  for i,tenant in enumerate(TENANTS)]
        self.assertNotEqual(matching[0]["claim_id"],matching[1]["claim_id"])
        for index,tenant in enumerate(TENANTS):
            self.assertEqual(self.get(chains[1-index][1],tenant=tenant,depth=2).status_code,404)
        denied=self.post(self.command(chains[1][0],chains[1][1],chains[0][2]),TENANTS[1])
        self.assertEqual(denied.status_code,404,denied.text)
        self.assertNotIn("observation_id",denied.json())
        page=self.get(chains[0][1],depth=2,limit=1)
        self.assertEqual(page.status_code,200,page.text)
        self.assertEqual(self.get(chains[1][1],tenant=TENANTS[1],depth=2,limit=1,cursor=page.json()["next_cursor"]).status_code,409)

    def test_04_hidden_intermediary_and_provenance_filter_before_expansion(self):
        root_source,bridge_source,target_source,provenance=[self.source() for _ in range(4)]
        root=self.resource(root_source)
        middle=self.resource(bridge_source,identity=True)
        target=self.resource(target_source)
        self.claim(provenance,root,middle)
        self.claim(provenance,middle,target,"accesses",qualifier="observed_use")
        for source in (root_source,target_source,provenance):
            self.grant(source,["read"])
        hidden=self.get(root,subject="graph-reader",depth=2)
        self.assertEqual(hidden.status_code,200,hidden.text)
        self.assertEqual(hidden.json()["edges"],[])
        self.assertEqual(hidden.json()["nodes"],[{"id":root,"kind":"asset"}])
        self.assertEqual(self.get(middle,subject="graph-reader").status_code,404)
        self.grant(bridge_source,["read"])
        visible=self.get(root,subject="graph-reader",depth=2,limit=1)
        self.assertEqual(visible.status_code,200,visible.text)
        token=visible.json()["next_cursor"]
        self.grant(provenance,[])
        self.assertEqual(self.get(root,subject="graph-reader",depth=2,limit=1,cursor=token).status_code,409)
        fresh=self.get(root,subject="graph-reader",depth=2)
        self.assertEqual(fresh.status_code,200,fresh.text)
        self.assertEqual(fresh.json()["edges"],[])

    def test_05_cursor_tamper_query_actor_and_retired_state(self):
        source,root,_,_,_=self.chain()
        first=self.get(root,depth=2,limit=1)
        self.assertEqual(first.status_code,200,first.text)
        token=first.json()["next_cursor"]
        changed=token[:-1]+("0" if token[-1]!="0" else "1")
        self.assertEqual(self.get(root,depth=2,limit=1,cursor=changed).status_code,409)
        for params in ({"depth":1,"limit":1},{"depth":2,"limit":2},{"depth":2,"limit":1,"direction":"outgoing"}):
            self.assertEqual(self.get(root,cursor=token,**params).status_code,409)
        self.grant(source,["read"])
        self.assertEqual(self.get(root,subject="graph-reader",depth=2,limit=1,cursor=token).status_code,409)
        self.admin("DELETE FROM qascp.graph_snapshot WHERE tenant_id=%s AND snapshot_id=%s",(TENANTS[0],token.split("~")[0]))
        self.assertEqual(self.get(root,depth=2,limit=1,cursor=token).status_code,409)

    def test_06_retained_pages_do_not_change_when_new_claims_commit(self):
        source,root,middle,_,receipts=self.chain()
        first=self.get(root,depth=2,limit=1)
        self.assertEqual(first.status_code,200,first.text)
        extra,_=self.claim(source,middle,root,"owns")
        final=self.get(root,depth=2,limit=1,cursor=first.json()["next_cursor"])
        self.assertEqual(final.status_code,200,final.text)
        ids={e["id"] for page in (first.json(),final.json()) for e in page["edges"]}
        self.assertEqual(ids,{r["claim_id"] for r in receipts})
        self.assertEqual(first.json()["snapshot"],final.json()["snapshot"])
        latest=self.get(root,depth=2)
        self.assertEqual(latest.status_code,200,latest.text)
        self.assertIn(extra["claim_id"],{e["id"] for e in latest.json()["edges"]})

    def test_07_audit_failure_rolls_back_claim_state_and_snapshot(self):
        source,root,middle,_,_=self.chain()
        raw=self.command(source,middle,root,"owns")
        position=self.admin("SELECT commit_position FROM qascp.graph_state WHERE tenant_id=%s",(TENANTS[0],))[0][0]
        self.admin("ALTER TABLE qascp.graph_audit ADD CONSTRAINT graph_assert_unavailable CHECK(action<>'graph.manual.assert') NOT VALID")
        try:
            response=self.post(raw)
            self.assertEqual(response.status_code,503,response.text)
            self.validate(response.json(),"Error")
            self.assertEqual(self.admin("SELECT count(*) FROM qascp.graph_manual_observation WHERE payload_digest=%s",(hashlib.sha256(raw).hexdigest(),)),[(0,)])
            self.assertEqual(self.admin("SELECT commit_position FROM qascp.graph_state WHERE tenant_id=%s",(TENANTS[0],))[0][0],position)
        finally:
            self.admin("ALTER TABLE qascp.graph_audit DROP CONSTRAINT graph_assert_unavailable")
        before=self.admin("SELECT count(*) FROM qascp.graph_snapshot")[0][0]
        self.admin("ALTER TABLE qascp.graph_audit ADD CONSTRAINT graph_read_unavailable CHECK(action<>'graph.neighborhood.read') NOT VALID")
        try:
            response=self.get(root,depth=2,limit=1)
            self.assertEqual(response.status_code,503,response.text)
            self.assertNotIn("nodes",response.json())
            self.assertEqual(self.admin("SELECT count(*) FROM qascp.graph_snapshot")[0][0],before)
        finally:
            self.admin("ALTER TABLE qascp.graph_audit DROP CONSTRAINT graph_read_unavailable")

    def test_08_known_and_nonhuman_denials_have_actual_actor_audit(self):
        for subject,actor,kind in (("graph-ungranted",UNGRANTED,"user"),("graph-connector",NONHUMAN,"connector")):
            response=self.get(str(uuid4()),subject=subject)
            self.assertEqual(response.status_code,403,response.text)
            self.assertEqual(self.admin("SELECT actor_id,actor_type,outcome FROM qascp.graph_audit WHERE correlation_id=%s",
                                        (response.json()["correlation_id"],)),[(actor,kind,"denied")])
        before=self.admin("SELECT count(*) FROM qascp.graph_audit")[0][0]
        self.assertEqual(self.get(str(uuid4()),subject="graph-unknown").status_code,403)
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.graph_audit")[0][0],before)
        source=self.source()
        raw=self.command(source,self.resource(source),self.resource(source,identity=True))
        denied=self.post(raw,subject="graph-connector")
        self.assertEqual(denied.status_code,403,denied.text)
        self.assertEqual(self.admin("SELECT actor_id,actor_type,outcome FROM qascp.graph_audit WHERE correlation_id=%s",
                                   (denied.json()["correlation_id"],)),[(NONHUMAN,"connector","denied")])

    def test_09_operator_cli_grant_is_explicit_and_audit_failure_rolls_back(self):
        path=self.lab.folder/"graph-operator.json"
        path.write_text(json.dumps({"admin_dsn":self.lab.admin,"graph_authorization":{"tenant":TENANTS[0],"actor":UNGRANTED,"write":False}}))
        path.chmod(0o600)
        result=subprocess.run([sys.executable,"-I",str(ROOT/"scripts/p2_operator.py"),"graph-authorize"],
                              env={**os.environ,"QASCP_OPERATOR_FILE":str(path)},capture_output=True,text=True,timeout=10,check=True)
        receipt=json.loads(result.stdout.strip().split("QASCP_OPERATOR_RECEIPT=")[1])
        self.assertEqual(self.admin("SELECT actor_id,actor_type FROM qascp.graph_audit WHERE audit_event_id=%s",(receipt["event_id"],)),[("db:postgres","workload")])
        before=self.admin("SELECT permissions,authorization_version FROM qascp.membership WHERE tenant_id=%s AND actor_id=%s",(TENANTS[0],UNGRANTED))[0]
        self.assertIn("graph:read",before[0])
        self.assertNotIn("graph:write",before[0])
        self.admin("ALTER TABLE qascp.graph_audit ADD CONSTRAINT graph_operator_unavailable CHECK(action<>'graph.authorize') NOT VALID")
        try:
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.lab.operator.authorize_graph(self.lab.admin,TENANTS[0],UNGRANTED,write=True)
            self.assertEqual(self.admin("SELECT permissions,authorization_version FROM qascp.membership WHERE tenant_id=%s AND actor_id=%s",(TENANTS[0],UNGRANTED))[0],before)
        finally:
            self.admin("ALTER TABLE qascp.graph_audit DROP CONSTRAINT graph_operator_unavailable")

    def test_10_http_authentication_json_history_and_body_guards(self):
        root=str(uuid4())
        url=f"/api/v2/graph/nodes/{root}/neighbors"
        response=self.lab.client.get(url)
        self.assertEqual(response.status_code,401)
        self.validate(response.json(),"Error")
        for params in ({"valid_at":"2026-12-01T00:00:00Z"},{"known_at":"2026-12-01T00:00:00Z"},{"depth":"3"},{"tenant_id":TENANTS[1]}):
            self.assertEqual(self.get(root,**params).status_code,400)
        duplicates=[("Authorization",self.headers()["Authorization"]),("X-Tenant-ID",TENANTS[0]),("X-Tenant-ID",TENANTS[1])]
        self.assertEqual(self.lab.client.get(url,headers=duplicates).status_code,400)
        source=self.source()
        left,right=self.resource(source),self.resource(source,identity=True)
        raw=self.command(source,left,right)
        self.assertEqual(self.post(raw[:-1]+b',"confidence":0.1}').status_code,400)
        invalid=json.loads(raw)
        invalid["actor_id"]=ACTOR
        self.assertEqual(self.post(json.dumps(invalid).encode()).status_code,400)
        for bad_time in ("2026-12-01X00:00:00Z","20261201T000000Z","2026-12-01T00:00:00.1234567Z"):
            invalid_time=json.loads(raw)
            invalid_time["observed_at"]=bad_time
            self.assertEqual(self.post(json.dumps(invalid_time).encode()).status_code,400)
        self.assertEqual(self.post(self.command(source,right,left)).status_code,400)
        self.assertEqual(self.post(b" "*16385).status_code,413)
        self.assertEqual(self.lab.client.request("GET",url,headers=self.headers(),content=b"{}").status_code,400)

    def test_11_database_tenant_fk_immutability_and_metadata_privileges(self):
        _,_,_,_,receipts=self.chain()
        record=self.admin("SELECT tenant_id,claim_id,provenance_source_id,observation_id,source_id,source_kind,target_id,target_kind,relation,qualifier,confidence,valid_from,valid_to,recorded_at FROM qascp.graph_claim WHERE tenant_id=%s AND claim_id=%s",
                          (TENANTS[0],receipts[0]["claim_id"]))[0]
        with psycopg.connect(self.lab.connections[TENANTS[1]]) as conn:
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[1],))
            foreign=list(record)
            foreign[0],foreign[1]=TENANTS[1],str(uuid4())
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                conn.execute("INSERT INTO qascp.graph_claim VALUES("+",".join(["%s"]*14)+")",foreign)
            conn.rollback()
        for statement in ("UPDATE qascp.graph_claim SET confidence=0.1","DELETE FROM qascp.graph_manual_observation","SELECT * FROM qascp.graph_audit","TRUNCATE qascp.graph_audit"):
            with psycopg.connect(self.lab.connections[TENANTS[0]]) as conn:
                conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[0],))
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement)
                conn.rollback()
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.admin("UPDATE qascp.graph_claim SET qualifier=NULL WHERE tenant_id=%s AND claim_id=%s",(TENANTS[0],receipts[1]["claim_id"]))
        with psycopg.connect(self.lab.admin) as conn:
            conn.execute("SET ROLE qascp_metadata")
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                conn.execute("SELECT * FROM qascp.graph_claim")
            conn.rollback()

    def test_12_graph_read_locks_serialize_actual_acl_revocation(self):
        source,root,_,_,_=self.chain()
        self.grant(source,["read"])
        self.admin("CREATE FUNCTION qascp.test_pause_graph_read() RETURNS trigger LANGUAGE plpgsql AS $graph_test$ BEGIN IF NEW.action='graph.neighborhood.read' THEN PERFORM pg_advisory_xact_lock(51783109); END IF; RETURN NEW; END $graph_test$")
        self.admin("CREATE TRIGGER test_pause_graph_read BEFORE INSERT ON qascp.graph_audit FOR EACH ROW EXECUTE FUNCTION qascp.test_pause_graph_read()")
        try:
            with psycopg.connect(self.lab.admin,autocommit=True) as blocker:
                blocker.execute("SELECT pg_advisory_lock(51783109)")
                try:
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        read=pool.submit(self.get,root,subject="graph-reader",depth=2,limit=1)
                        waiting=0
                        for _ in range(30):
                            waiting=self.admin("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE 'INSERT INTO qascp.graph_audit%%'")[0][0]
                            if waiting:
                                break
                            time.sleep(0.01)
                        self.assertTrue(waiting,"Graph read did not reach its actual locked audit point")
                        version=self.admin("SELECT version FROM qascp.inventory_acl WHERE tenant_id=%s AND source_id=%s AND actor_id=%s",(TENANTS[0],source,READER))[0][0]
                        revoke=pool.submit(self.lab.client.put,f"/api/v2/inventory/sources/{source}/access/{READER}",headers=self.headers(),
                                           json={"schema_version":"0.1","expected_version":version,"permissions":[],"active":False})
                        locked=0
                        for _ in range(30):
                            locked=self.admin("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE 'SELECT owner_actor_id%%'")[0][0]
                            if locked:
                                break
                            time.sleep(0.01)
                        self.assertTrue(locked,"ACL revocation did not wait on the graph policy lock")
                        self.assertFalse(revoke.done())
                        blocker.execute("SELECT pg_advisory_unlock(51783109)")
                        allowed,revoked=read.result(timeout=5),revoke.result(timeout=5)
                        self.assertEqual(allowed.status_code,200,allowed.text)
                        self.assertEqual(revoked.status_code,200,revoked.text)
                finally:
                    blocker.execute("SELECT pg_advisory_unlock(51783109)")
            self.assertEqual(self.get(root,subject="graph-reader").status_code,404)
        finally:
            self.admin("DROP TRIGGER test_pause_graph_read ON qascp.graph_audit")
            self.admin("DROP FUNCTION qascp.test_pause_graph_read()")

    def test_13_upgrade003_preserves_existing_resources_snapshots_and_permissions(self):
        lab=Lab.__new__(Lab)
        self.addCleanup(lab.close)
        lab.__init__(baseline_only=True)
        class Resources:
            def __init__(self,folder):
                self.folder=folder
            def joinpath(self,name):
                return self.folder
        with tempfile.TemporaryDirectory() as folder:
            for name in ("001_tenancy.sql","002_inventory.sql","003_graph_snapshots.sql"):
                (Path(folder)/name).write_bytes(files("qascp").joinpath("migrations/"+name).read_bytes())
            with patch("qascp.migrate.files",return_value=Resources(Path(folder))):
                migrate(lab.migrator)
        self.assertEqual(lab.request().status_code,200)
        lab.operator.authorize_inventory(lab.admin,TENANTS[0],ACTOR)
        headers={"Authorization":"Bearer "+lab.issuer.token(),"X-Tenant-ID":TENANTS[0]}
        created=lab.client.post("/api/v2/inventory/sources",headers=headers,json={"schema_version":"0.1","display_name":"Synthetic pre004 source"})
        self.assertEqual(created.status_code,201,created.text)
        source=created.json()["source_id"]
        created=lab.client.post(f"/api/v2/inventory/sources/{source}/resources",headers=headers,
                                json={"schema_version":"0.1","source_record_id":"pre004-asset","resource":ASSET})
        self.assertEqual(created.status_code,201,created.text)
        asset=created.json()["resource_id"]
        # Explicit baseline003 synthetic fixture, not a migration permission grant.
        with psycopg.connect(lab.admin) as conn:
            conn.execute("UPDATE qascp.membership SET permissions=permissions||ARRAY['graph:read'],authorization_version=authorization_version+1 WHERE tenant_id=%s AND actor_id=%s",(TENANTS[0],ACTOR))
        now=datetime.now(timezone.utc)
        scope=Scope(TENANTS[0],ACTOR,"synthetic-pre004-policy")
        retained=Snapshot(scope,str(uuid4()),str(uuid4()),"pre004-position",now,now,now+timedelta(seconds=300),(Node(asset,"asset"),),())
        with psycopg.connect(lab.connections[TENANTS[0]]) as conn:
            with conn.transaction():
                PostgresSnapshots().save(conn,retained,scope,str(uuid4()))
        with psycopg.connect(lab.admin) as conn:
            before=conn.execute("SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version").fetchall()
            members=conn.execute("SELECT tenant_id,actor_id,permissions,authorization_version FROM qascp.membership ORDER BY tenant_id").fetchall()
        receipt=migrate(lab.migrator)
        self.assertEqual(receipt["applied_versions"],["004_manual_graph.sql","005_manual_outbox.sql","006_connector_intake.sql","007_observation_resolution.sql","008_event_materialization.sql","009_event_projection.sql"])
        with psycopg.connect(lab.admin) as conn:
            self.assertEqual(conn.execute("SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version").fetchall()[:3],before)
            self.assertEqual(conn.execute("SELECT tenant_id,actor_id,permissions,authorization_version FROM qascp.membership ORDER BY tenant_id").fetchall(),members)
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.graph_claim").fetchone()[0],0)
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.graph_snapshot WHERE tenant_id=%s AND snapshot_id=%s",(TENANTS[0],retained.snapshot_id)).fetchone()[0],1)
        self.assertEqual(lab.request().status_code,200)
        self.assertEqual(migrate(lab.migrator)["applied_versions"],[])
        self.assertEqual(lab.client.get("/api/v2/inventory/resources/"+asset,headers=headers).status_code,200)
        with psycopg.connect(lab.admin) as conn:
            conn.execute("INSERT INTO qascp.membership VALUES(%s,%s,%s,'graph-reader','user',true,1,ARRAY['tenancy:read'])",
                         (TENANTS[0],READER,lab.issuer.url))
        lab.operator.authorize_graph(lab.admin,TENANTS[0],READER,write=False)
        granted=lab.client.put(f"/api/v2/inventory/sources/{source}/access/{READER}",headers=headers,
                               json={"schema_version":"0.1","expected_version":0,"permissions":["read"],"active":True})
        self.assertEqual(granted.status_code,200,granted.text)
        reader_headers={"Authorization":"Bearer "+lab.issuer.token(sub="graph-reader"),"X-Tenant-ID":TENANTS[0]}
        first=lab.client.get(f"/api/v2/graph/nodes/{asset}/neighbors",headers=reader_headers)
        self.assertEqual(first.status_code,200,first.text)
        first_page=first.json()
        jsonschema.Draft202012Validator(self.page_schema,format_checker=jsonschema.FormatChecker()).validate(first_page)
        self.assertEqual(first_page["nodes"],[{"id":asset,"kind":"asset"}])
        self.assertEqual(first_page["edges"],[])
        self.assertEqual(first_page["snapshot"]["projection_state"],"unknown")
        with psycopg.connect(lab.admin) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.graph_manual_observation").fetchone()[0],0)
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.graph_claim").fetchone()[0],0)
            initialization=conn.execute("SELECT s.commit_position,a.action,a.actor_id,a.actor_type,a.outcome "
                                        "FROM qascp.graph_state s JOIN qascp.graph_audit a "
                                        "ON a.tenant_id=s.tenant_id AND a.audit_event_id=s.last_audit_event_id "
                                        "WHERE s.tenant_id=%s",(TENANTS[0],)).fetchone()
            self.assertEqual(initialization,(0,"graph.neighborhood.read",READER,"user","succeeded"))
        lab.operator.authorize_graph(lab.admin,TENANTS[0],ACTOR,write=True)
        hidden=lab.client.post("/api/v2/inventory/sources",headers=headers,
                               json={"schema_version":"0.1","display_name":"Synthetic hidden manual provenance"})
        self.assertEqual(hidden.status_code,201,hidden.text)
        hidden_source=hidden.json()["source_id"]
        hidden_ids=[]
        for key,data in (("hidden-asset",ASSET),("hidden-identity",IDENTITY)):
            hidden_resource=lab.client.post(f"/api/v2/inventory/sources/{hidden_source}/resources",headers=headers,
                                            json={"schema_version":"0.1","source_record_id":key,"resource":data})
            self.assertEqual(hidden_resource.status_code,201,hidden_resource.text)
            hidden_ids.append(hidden_resource.json()["resource_id"])
        hidden_raw=self.command(hidden_source,*hidden_ids)
        hidden_fact=lab.client.post("/api/v2/graph/manual-claims",
                                    headers={**headers,"Content-Type":"application/json"},content=hidden_raw)
        self.assertEqual(hidden_fact.status_code,201,hidden_fact.text)
        again=lab.client.get(f"/api/v2/graph/nodes/{asset}/neighbors",headers=reader_headers)
        self.assertEqual(again.status_code,first.status_code,again.text)
        next_page=again.json()
        jsonschema.Draft202012Validator(self.page_schema,format_checker=jsonschema.FormatChecker()).validate(next_page)
        for field in ("tenant_id","root_id","nodes","edges","truncated"):
            self.assertEqual(next_page[field],first_page[field])
        for field in ("projection_state","generation_id"):
            self.assertEqual(next_page["snapshot"][field],first_page["snapshot"][field])
        public_before=json.loads(first.text)
        public_after=json.loads(again.text)
        for page in (public_before,public_after):
            for field in ("snapshot_id","knowledge_cutoff","valid_at","expires_at"):
                del page["snapshot"][field]
        # Compare the entire wire response, including any future schema-allowed
        # optional fields. Only the four named fresh snapshot fields may vary.
        self.assertEqual(public_after,public_before)
        self.assertNotIn("next_cursor",first_page)
        self.assertNotIn("next_cursor",next_page)
        self.assertNotIn(hidden_fact.json()["claim_id"],again.text)
        self.assertNotIn(hidden_fact.json()["observation_id"],again.text)
        with psycopg.connect(lab.admin) as conn:
            self.assertEqual(conn.execute("SELECT commit_position FROM qascp.graph_state WHERE tenant_id=%s",(TENANTS[0],)).fetchone()[0],1)
        created=lab.client.post(f"/api/v2/inventory/sources/{source}/resources",headers=headers,
                                json={"schema_version":"0.1","source_record_id":"post004-identity","resource":IDENTITY})
        self.assertEqual(created.status_code,201,created.text)
        raw=self.command(source,asset,created.json()["resource_id"])
        produced=lab.client.post("/api/v2/graph/manual-claims",headers={**headers,"Content-Type":"application/json"},content=raw)
        self.assertEqual(produced.status_code,201,produced.text)
        current=lab.client.get(f"/api/v2/graph/nodes/{asset}/neighbors",headers=headers)
        self.assertEqual(current.status_code,200,current.text)
        self.assertEqual([e["id"] for e in current.json()["edges"]],[produced.json()["claim_id"]])

    def test_14_concurrent_identical_requests_commit_one_fact(self):
        source=self.source()
        left,right=self.resource(source),self.resource(source,identity=True)
        raw=self.command(source,left,right,key="concurrent-manual-key")
        rows=self.admin("SELECT commit_position FROM qascp.graph_state WHERE tenant_id=%s",(TENANTS[0],))
        before=rows[0][0] if rows else 0
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:self.post(raw),range(2)))
        self.assertEqual(sorted(r.status_code for r in results),[200,201],[r.text for r in results])
        self.assertEqual(len({r.json()["claim_id"] for r in results}),1)
        self.assertEqual(len({r.json()["observation_id"] for r in results}),1)
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.graph_manual_observation WHERE tenant_id=%s AND source_id=%s",(TENANTS[0],source)),[(1,)])
        self.assertEqual(self.admin("SELECT commit_position FROM qascp.graph_state WHERE tenant_id=%s",(TENANTS[0],))[0][0],before+1)

if __name__=="__main__":
    unittest.main()
