"""Controlled installed CLI and real authorized graph with durable T3 effects."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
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
from qascp.event_projector import project
from qascp.migrate import migrate
from support import ACTOR,Lab,ROOT,TENANTS
import test_event_materialization as event_tests


class EventProjection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lab=Lab.__new__(Lab);cls.addClassCleanup(cls.lab.close);cls.lab.__init__()
        for tenant in TENANTS:
            cls.lab.operator.authorize_inventory(cls.lab.admin,tenant,ACTOR)
            cls.lab.operator.authorize_graph(cls.lab.admin,tenant,ACTOR,write=True)
        cls.receipt=json.loads((ROOT/'contracts/qascp-2/graph/consumer-receipt-v2.schema.json').read_text())
        cls.page=json.loads((ROOT/'contracts/qascp-2/graph/neighborhood-page.schema.json').read_text())

    def helper(self,lab=None):
        h=event_tests.EventMaterialization(methodName='runTest');h.lab=lab or self.lab
        h.contract=json.loads((ROOT/'contracts/p2/event-openapi-0.1.json').read_text())
        return h

    def admin(self,sql,params=(),lab=None):
        return self.helper(lab).admin(sql,params,lab)

    def fixture(self,tenant=TENANTS[0],grant=True,lab=None):
        lab=lab or self.lab;h=self.helper(lab);f=h.fixture(tenant,lab=lab)
        response=h.request(f,True,lab=lab);self.assertEqual(response.status_code,201,response.text)
        f['event']=response.json()['event_id']
        if grant: lab.operator.authorize_projection(lab.admin,tenant,f['connector'],True,0)
        return f

    def run_projection(self,f,confidence=0.4,lab=None):
        lab=lab or self.lab
        result=project(lab.connections[f['tenant']],{'tenant_id':f['tenant'],'event_id':f['event'],'confidence':confidence})
        jsonschema.Draft202012Validator(self.receipt,format_checker=jsonschema.FormatChecker()).validate(result)
        return result

    def graph(self,root,tenant=TENANTS[0],subject='same-subject',query='',lab=None):
        lab=lab or self.lab;headers=self.helper(lab).helper(lab).headers(tenant,subject,lab)
        response=lab.client.get('/api/v2/graph/nodes/'+root+'/neighbors'+query,headers=headers)
        if response.status_code==200:
            jsonschema.Draft202012Validator(self.page,format_checker=jsonschema.FormatChecker()).validate(response.json())
        self.assertEqual(response.headers['cache-control'],'no-store')
        return response

    def counts(self):
        return [self.admin('SELECT count(*) FROM qascp.'+table)[0][0] for table in
                ('event_projection','event_projection_edge','projection_receipt')]

    def test_01_actual_processed_receipt_atomic_checkpoint_audit_and_graph(self):
        f=self.fixture();before=self.admin('SELECT commit_position FROM qascp.graph_state WHERE tenant_id=%s',(f['tenant'],))
        receipt=self.run_projection(f);self.assertEqual(receipt['outcome'],'processed')
        notification=self.admin('SELECT outbox_event_id::text FROM qascp.event_record WHERE tenant_id=%s AND resource_id=%s',(f['tenant'],f['event']))[0][0]
        self.assertEqual(receipt['event_id'],notification)
        self.assertEqual(receipt['consumer_workload_id'],'db:qascp_t_'+f['tenant'].replace('-',''))
        audit=self.admin('SELECT actor_id,actor_type,action,outcome FROM qascp.graph_audit WHERE tenant_id=%s AND audit_event_id=%s',(f['tenant'],receipt['audit_event_id']))
        self.assertEqual(audit,[(receipt['consumer_workload_id'],'workload','graph.event.project','succeeded')])
        position=self.admin('SELECT commit_position FROM qascp.graph_state WHERE tenant_id=%s',(f['tenant'],))[0][0]
        self.assertEqual(position,(before[0][0] if before else 0)+1)
        response=self.graph(f['event']);self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(len(response.json()['edges']),1)
        edge=response.json()['edges'][0]
        self.assertEqual((edge['source_id'],edge['target_id'],edge['relation'],edge['confidence']),
                         (f['event'],f['bindings'][0]['resource_id'],'observed_on',0.4))
        self.assertEqual(edge['observation_id'],f['observation'])
        self.assertEqual(response.json()['snapshot']['projection_state'],'unknown')
        self.assertEqual(self.graph(f['bindings'][0]['resource_id']).json()['edges'][0]['id'],edge['id'])
        self.assertEqual(self.admin('SELECT count(*) FROM qascp.graph_claim'),[(0,)])

    def test_02_concurrent_retries_one_processed_effect_and_duplicate_receipts(self):
        f=self.fixture()
        with ThreadPoolExecutor(max_workers=3) as executor:
            receipts=list(executor.map(lambda _:self.run_projection(f),range(3)))
        self.assertEqual(sorted(v['outcome'] for v in receipts),['duplicate','duplicate','processed'])
        processed=next(v for v in receipts if v['outcome']=='processed')
        self.assertEqual({v['duplicate_of_receipt_id'] for v in receipts if v['outcome']=='duplicate'},{processed['receipt_id']})
        state=self.admin('SELECT commit_position FROM qascp.graph_state WHERE tenant_id=%s',(f['tenant'],))
        with self.assertRaises(ValueError): self.run_projection(f,0.7)
        self.assertEqual(self.admin('SELECT commit_position FROM qascp.graph_state WHERE tenant_id=%s',(f['tenant'],)),state)
        self.assertEqual(self.admin('SELECT count(*) FROM qascp.event_projection WHERE tenant_id=%s AND resource_id=%s',(f['tenant'],f['event'])),[(1,)])

    def test_03_no_grant_and_revoked_grant_block_projection_and_current_graph(self):
        f=self.fixture(grant=False);before=self.counts()
        with self.assertRaises(ValueError): self.run_projection(f)
        self.assertEqual(self.counts(),before);self.assertEqual(self.graph(f['event']).status_code,404)
        self.lab.operator.authorize_projection(self.lab.admin,f['tenant'],f['connector'],True,0)
        self.run_projection(f)
        self.lab.operator.authorize_projection(self.lab.admin,f['tenant'],f['connector'],False,1)
        with self.assertRaises(ValueError): self.run_projection(f)
        self.assertEqual(self.graph(f['event']).status_code,404)
        self.lab.operator.authorize_projection(self.lab.admin,f['tenant'],f['connector'],True,2)
        self.assertEqual(self.run_projection(f)['outcome'],'duplicate')

    def test_04_connector_and_source_revocation_hold_before_payload_and_effects(self):
        for table,key in (('connector_registration','connector_id'),('inventory_source','source_id'),('membership','actor_id')):
            f=self.fixture();identifier=f[{'connector_id':'connector','source_id':'source','actor_id':'actor'}[key]];before=self.counts()
            self.admin('UPDATE qascp.'+table+' SET active=false WHERE tenant_id=%s AND '+key+'=%s',(f['tenant'],identifier))
            try:
                with self.assertRaises(ValueError): self.run_projection(f)
                self.assertEqual(self.graph(f['event']).status_code,404)
                self.assertEqual(self.counts(),before)
            finally: self.admin('UPDATE qascp.'+table+' SET active=true WHERE tenant_id=%s AND '+key+'=%s',(f['tenant'],identifier))

    def test_05_required_audit_and_edge_failure_roll_back_checkpoint_and_receipt(self):
        for table,condition in (('graph_audit',"action<>'graph.event.project'"),('event_projection_edge','false')):
            f=self.fixture();before=self.counts();state=self.admin('SELECT * FROM qascp.graph_state WHERE tenant_id=%s',(f['tenant'],))
            self.admin('ALTER TABLE qascp.'+table+' ADD CONSTRAINT synthetic_projection_failure CHECK('+condition+') NOT VALID')
            try:
                with self.assertRaises(psycopg.errors.CheckViolation): self.run_projection(f)
            finally: self.admin('ALTER TABLE qascp.'+table+' DROP CONSTRAINT synthetic_projection_failure')
            self.assertEqual(self.counts(),before)
            self.assertEqual(self.admin('SELECT * FROM qascp.graph_state WHERE tenant_id=%s',(f['tenant'],)),state)
            self.assertEqual(self.run_projection(f)['outcome'],'processed')

    def test_06_current_human_namespace_source_and_global_permissions_before_graph(self):
        f=self.fixture();self.run_projection(f)
        self.lab.operator.authorize_resolution(self.lab.admin,f['tenant'],f['connector'],ACTOR,f['source'],False,1)
        self.assertEqual(self.graph(f['event']).status_code,404)
        self.assertEqual(self.graph(f['bindings'][0]['resource_id']).json()['edges'],[])
        self.lab.operator.authorize_resolution(self.lab.admin,f['tenant'],f['connector'],ACTOR,f['source'],True,2)
        self.assertEqual(self.graph(f['event']).status_code,200)
        self.admin("UPDATE qascp.inventory_acl SET permissions=ARRAY['read'],version=version+1 WHERE tenant_id=%s AND source_id=%s AND actor_id=%s",
                   (f['tenant'],f['source'],ACTOR))
        self.assertEqual(self.graph(f['event']).status_code,404)
        self.assertEqual(self.graph(f['bindings'][0]['resource_id']).json()['edges'],[])

    def test_07_two_tenants_role_context_fks_and_immutable_storage(self):
        a,b=self.fixture(),self.fixture(TENANTS[1]);self.run_projection(a);self.run_projection(b)
        self.assertEqual(self.graph(a['event'],TENANTS[1]).status_code,404)
        with self.assertRaises(ValueError): project(self.lab.connections[a['tenant']],{'tenant_id':b['tenant'],'event_id':b['event'],'confidence':0.4})
        with self.assertRaises(ValueError): project(self.lab.connections[a['tenant']],{'tenant_id':a['tenant'],'event_id':b['event'],'confidence':0.4})
        role='qascp_t_'+a['tenant'].replace('-','')
        before=self.counts()
        self.admin(psycopg.sql.SQL('ALTER ROLE {} CREATEDB').format(psycopg.sql.Identifier(role)))
        try:
            with self.assertRaises(ValueError): self.run_projection(a)
            self.assertEqual(self.counts(),before)
        finally: self.admin(psycopg.sql.SQL('ALTER ROLE {} NOCREATEDB').format(psycopg.sql.Identifier(role)))
        with psycopg.connect(self.lab.connections[a['tenant']]) as conn:
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(b['tenant'],))
            self.assertEqual(conn.execute('SELECT * FROM qascp.event_projection WHERE tenant_id=%s',(b['tenant'],)).fetchall(),[])
            conn.rollback();conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(a['tenant'],))
            for table in ('event_projection','event_projection_edge','projection_receipt'):
                for statement in ('UPDATE qascp.'+table+' SET tenant_id=tenant_id','DELETE FROM qascp.'+table,'TRUNCATE qascp.'+table):
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        with conn.transaction(): conn.execute(statement)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction(): conn.execute('SELECT * FROM qascp.projector_grant')
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                with conn.transaction():
                    conn.execute("INSERT INTO qascp.event_projection_edge VALUES(%s,%s,%s,%s,%s,'asset')",
                                 (a['tenant'],str(uuid4()),a['event'],a['resolution'],b['bindings'][0]['resource_id']))
            conn.rollback()
        with psycopg.connect(self.lab.admin) as conn:
            conn.execute('SET ROLE qascp_metadata')
            with self.assertRaises(psycopg.errors.InsufficientPrivilege): conn.execute('SELECT * FROM qascp.projection_receipt')
            conn.rollback()

    def test_08_installed_private_file_cli_receipt_and_safe_failure(self):
        f=self.fixture(grant=False)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'projector.json'
            operator=Path(folder)/'operator.json'
            operator.write_text(json.dumps({'admin_dsn':self.lab.admin,'projection_authorization':
                {'tenant':f['tenant'],'connector':f['connector'],'active':True,'expected_version':0}}))
            operator.chmod(0o600)
            granted=subprocess.run([sys.executable,str(ROOT/'scripts/p2_operator.py'),'projection-authorize'],
                env={**os.environ,'QASCP_OPERATOR_FILE':str(operator)},capture_output=True,text=True,timeout=10)
            self.assertEqual(granted.returncode,0,granted.stderr)
            grant=json.loads(granted.stdout.strip().split('QASCP_OPERATOR_RECEIPT=')[1])
            self.assertEqual(grant['version'],1)
            path.write_text(json.dumps({'tenant_dsn':self.lab.connections[f['tenant']],
                                       'command':{'tenant_id':f['tenant'],'event_id':f['event'],'confidence':0.4}}))
            path.chmod(0o600)
            executable=str(Path(sys.executable).with_name('qascp-project-event'))
            result=subprocess.run([executable],env={**os.environ,'QASCP_PROJECTOR_FILE':str(path)},capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            receipt=json.loads(result.stdout.strip().split('QASCP_PROJECTION_RECEIPT=')[1])
            jsonschema.validate(receipt,self.receipt);self.assertEqual(receipt['outcome'],'processed')
            path.chmod(0o644)
            denied=subprocess.run([executable],env={**os.environ,'QASCP_PROJECTOR_FILE':str(path)},capture_output=True,text=True,timeout=10)
            self.assertNotEqual(denied.returncode,0);self.assertNotIn('password',denied.stdout+denied.stderr)

    def test_09_nonempty008_upgrade_preserves_prior_records_without_backfill(self):
        lab=Lab.__new__(Lab);self.addCleanup(lab.close);lab.__init__(baseline_only=True)
        class Resources:
            def __init__(self,path): self.path=path
            def joinpath(self,name): return self.path
        with tempfile.TemporaryDirectory() as folder:
            for p in files('qascp').joinpath('migrations').iterdir():
                if p.name<'009': Path(folder,p.name).write_bytes(p.read_bytes())
            with patch('qascp.migrate.files',return_value=Resources(Path(folder))): migrate(lab.migrator)
        lab.operator.authorize_inventory(lab.admin,TENANTS[0],ACTOR)
        f=self.fixture(grant=False,lab=lab)
        tables=('membership','event_record','event_outbox','event_audit','external_observation','observation_resolution','resource_registry')
        before={t:self.admin('SELECT * FROM qascp.'+t+' ORDER BY 1,2',lab=lab) for t in tables}
        history=self.admin('SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version',lab=lab)
        self.assertEqual(migrate(lab.migrator)['applied_versions'],['009_event_projection.sql'])
        for t in tables: self.assertEqual(self.admin('SELECT * FROM qascp.'+t+' ORDER BY 1,2',lab=lab),before[t])
        self.assertEqual(self.admin('SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version',lab=lab)[:8],history)
        self.assertEqual(self.admin('SELECT count(*) FROM qascp.event_projection',lab=lab),[(0,)])
        lab.operator.authorize_projection(lab.admin,f['tenant'],f['connector'],True,0)
        self.assertEqual(self.run_projection(f,lab=lab)['outcome'],'processed')
        lab.operator.authorize_graph(lab.admin,TENANTS[0],ACTOR,write=True)
        self.assertEqual(self.graph(f['event'],lab=lab).status_code,200)

    def test_10_cursor_snapshot_excludes_later_projection_and_revocation_restarts(self):
        f=self.fixture();h=self.helper().helper()
        second_asset=h.create_resource(f['source'])
        refs=[*({'kind':x['kind'],'source_id':x['source_id']} for x in f['bindings']),{'kind':'asset','source_id':'second-asset'}]
        observation=h.intake(f['tenant'],f['connector'],f['subject'],refs)
        second={**f,'observation':observation,'bindings':[*f['bindings'],{'kind':'asset','source_id':'second-asset','resource_id':second_asset}]}
        resolved=h.request(second,True);self.assertEqual(resolved.status_code,201,resolved.text);second['resolution']=resolved.json()['resolution_id']
        materialized=self.helper().request(second,True);self.assertEqual(materialized.status_code,201,materialized.text);second['event']=materialized.json()['event_id']
        self.run_projection(second)
        first=self.graph(second['event'],query='?depth=2&limit=1');self.assertEqual(first.status_code,200,first.text)
        cursor=first.json()['next_cursor']
        self.run_projection(f)
        self.assertEqual(len(self.graph(second['event'],query='?depth=2').json()['edges']),3)
        continued=self.graph(second['event'],query='?depth=2&limit=1&cursor='+cursor)
        self.assertEqual(continued.status_code,200,continued.text)
        self.assertEqual(len(first.json()['edges'])+len(continued.json()['edges']),2)
        self.lab.operator.authorize_projection(self.lab.admin,f['tenant'],f['connector'],False,1)
        self.assertIn(self.graph(second['event'],query='?depth=2&limit=1&cursor='+cursor).status_code,(404,409))

    def test_11_incomplete_persisted_projection_fails_closed_and_replay(self):
        f=self.fixture();self.run_projection(f)
        row=self.admin('DELETE FROM qascp.event_projection_edge WHERE tenant_id=%s AND event_resource_id=%s RETURNING *',(f['tenant'],f['event']))[0]
        try:
            self.assertEqual(self.graph(f['event']).status_code,503)
            with self.assertRaises(RuntimeError): self.run_projection(f)
        finally:
            # Restore through the authenticated tenant role so deferred FORCE-RLS
            # checks inspect the actual tenant rather than an unbound DBA session.
            with closing(psycopg.connect(self.lab.connections[f['tenant']],autocommit=True)) as conn:
                with conn.transaction():
                    conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(f['tenant'],))
                    conn.execute('INSERT INTO qascp.event_projection_edge VALUES(%s,%s,%s,%s,%s,%s)',row)
        self.assertEqual(self.graph(f['event']).status_code,200)

    def test_12_workload_grant_lock_held_until_projection_audit_commit(self):
        f=self.fixture()
        self.admin("CREATE FUNCTION qascp.synthetic_projection_pause() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
                   "IF NEW.action='graph.event.project' AND NEW.outcome='succeeded' THEN PERFORM pg_advisory_xact_lock(51783241); END IF; RETURN NEW; END $$")
        self.admin('CREATE TRIGGER synthetic_projection_pause BEFORE INSERT ON qascp.graph_audit FOR EACH ROW EXECUTE FUNCTION qascp.synthetic_projection_pause()')
        try:
            with psycopg.connect(self.lab.admin,autocommit=True) as blocker:
                blocker.execute('SELECT pg_advisory_lock(51783241)')
                try:
                    with ThreadPoolExecutor(max_workers=2) as executor:
                        running=executor.submit(self.run_projection,f)
                        waiting=False
                        for _ in range(30):
                            waiting=bool(self.admin("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE 'INSERT INTO qascp.graph_audit%%'")[0][0])
                            if waiting: break
                            time.sleep(0.01)
                        self.assertTrue(waiting)
                        revoke=executor.submit(self.lab.operator.authorize_projection,self.lab.admin,f['tenant'],f['connector'],False,1)
                        blocked=False
                        for _ in range(30):
                            blocked=bool(self.admin("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE 'SELECT version FROM qascp.projector_grant%%'")[0][0])
                            if blocked: break
                            time.sleep(0.01)
                        self.assertTrue(blocked);self.assertFalse(revoke.done())
                        blocker.execute('SELECT pg_advisory_unlock(51783241)')
                        self.assertEqual(running.result(timeout=5)['outcome'],'processed');self.assertEqual(revoke.result(timeout=5)['version'],2)
                finally: blocker.execute('SELECT pg_advisory_unlock(51783241)')
            with self.assertRaises(ValueError): self.run_projection(f)
        finally:
            self.admin('DROP TRIGGER synthetic_projection_pause ON qascp.graph_audit')
            self.admin('DROP FUNCTION qascp.synthetic_projection_pause()')

    def test_13_unsupported_precision_future_time_and_identity_only_remain_pending(self):
        f=self.fixture();h=self.helper().helper()
        for stamp,resources in (
            ('2026-12-06T00:00:00.123456789Z',[{'kind':x['kind'],'source_id':x['source_id']} for x in f['bindings']]),
            ('2099-01-01T00:00:00Z',[{'kind':x['kind'],'source_id':x['source_id']} for x in f['bindings']]),
            ('2026-12-06T00:00:00Z',[{'kind':'identity','source_id':f['bindings'][1]['source_id']}])):
            headers={'Authorization':'Bearer '+self.lab.issuer.token(sub=f['subject'],amr=[]),'X-Tenant-ID':f['tenant']}
            response=self.lab.client.post('/api/v2/observations',headers=headers,
                json={'schema_version':'1.0','connector_id':f['connector'],'source_event_id':str(uuid4()),'observed_at':stamp,
                      'event_type':'login.failed','resources':resources})
            self.assertEqual(response.status_code,201,response.text)
            selected=[x for x in f['bindings'] if (x['kind'],x['source_id']) in {(x['kind'],x['source_id']) for x in resources}]
            item={**f,'observation':response.json()['observation_id'],'bindings':selected}
            resolved=h.request(item,True);self.assertEqual(resolved.status_code,201,resolved.text);item['resolution']=resolved.json()['resolution_id']
            materialized=self.helper().request(item,True);self.assertEqual(materialized.status_code,201,materialized.text);item['event']=materialized.json()['event_id']
            before=self.counts()
            with self.assertRaises(ValueError): self.run_projection(item)
            self.assertEqual(self.counts(),before);self.assertEqual(self.graph(item['event']).status_code,404)

    def test_14_deferred_processed_receipt_without_effects_is_rejected(self):
        f=self.fixture();before=self.counts()
        notification=self.admin('SELECT outbox_event_id::text FROM qascp.event_record WHERE tenant_id=%s AND resource_id=%s',(f['tenant'],f['event']))[0][0]
        audit=self.admin("SELECT audit_event_id::text FROM qascp.graph_audit WHERE tenant_id=%s AND action='graph.projection.authorize' AND resource_id=%s",
                         (f['tenant'],f['connector']))[0][0]
        with closing(psycopg.connect(self.lab.connections[f['tenant']],autocommit=True)) as conn:
            with self.assertRaises(psycopg.errors.CheckViolation):
                with conn.transaction():
                    conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(f['tenant'],))
                    conn.execute("INSERT INTO qascp.projection_receipt(tenant_id,receipt_id,event_id,consumer_workload_id,authorization_version,"
                                 "outcome,audit_event_id,correlation_id) VALUES(%s,%s,%s,'db:'||session_user,'synthetic-incomplete-probe','processed',%s,%s)",
                                 (f['tenant'],str(uuid4()),notification,audit,str(uuid4())))
        self.assertEqual(self.counts(),before)
