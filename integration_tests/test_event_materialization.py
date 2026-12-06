"""Real installed T2 events: current authority, atomic ownership and outbox."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from importlib.resources import files
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4
import jsonschema
import psycopg
from qascp.migrate import migrate
from support import ACTOR,Lab,ROOT,TENANTS
import test_observation_resolution as resolution_tests


class EventMaterialization(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lab=Lab.__new__(Lab);cls.addClassCleanup(cls.lab.close);cls.lab.__init__()
        for tenant in TENANTS:
            cls.lab.operator.authorize_inventory(cls.lab.admin,tenant,ACTOR)
        cls.contract=json.loads((ROOT/'contracts/p2/event-openapi-0.1.json').read_text())
        cls.outbox=json.loads((ROOT/'contracts/qascp-2/outbox-event.schema.json').read_text())

    def helper(self,lab=None):
        # Reuse original fixtures without importing/inheriting a discoverable TestCase.
        helper=resolution_tests.ObservationResolution(methodName='runTest')
        helper.lab=lab or self.lab
        helper.contract=json.loads((ROOT/'contracts/p2/resolution-openapi-0.1.json').read_text())
        return helper

    def fixture(self,tenant=TENANTS[0],resolved=True,lab=None,keys=None):
        helper=self.helper(lab);f=helper.fixture(tenant,lab=lab,keys=keys)
        if resolved:
            response=helper.request(f,True,lab=lab)
            self.assertEqual(response.status_code,201,response.text)
            f['resolution']=response.json()['resolution_id']
        return f

    def admin(self,statement,params=(),lab=None):
        return self.helper(lab).admin(statement,params,lab)

    def request(self,f,writing=False,command=None,subject='same-subject',tenant=None,lab=None):
        lab=lab or self.lab
        path='/api/v2/observations/'+f['observation']+'/event'
        headers=self.helper(lab).headers(tenant or f['tenant'],subject,lab)
        response=(lab.client.post(path,headers=headers,json=command if command is not None else
                  {'schema_version':'0.1','resolution_id':f.get('resolution',str(uuid4()))}) if writing else
                  lab.client.get(path,headers=headers))
        schema={'$ref':'#/components/schemas/'+('Event' if response.status_code in (200,201) else 'Error'),
                'components':self.contract['components']}
        jsonschema.Draft202012Validator(schema,format_checker=jsonschema.FormatChecker()).validate(response.json())
        self.assertEqual(response.headers['cache-control'],'no-store')
        return response

    def counts(self):
        return [self.admin('SELECT count(*) FROM qascp.'+table)[0][0]
                for table in ('event_record','event_outbox','event_audit','resource_registry')]

    def test_01_materialization_provenance_real_audit_outbox_and_earlier_reads(self):
        f=self.fixture();result=self.request(f,True)
        self.assertEqual(result.status_code,201,result.text);event=result.json()
        self.assertEqual(event['bindings'],f['bindings'])
        self.assertEqual((event['projection_state'],event['evidence_state']),('pending','unavailable'))
        self.assertEqual(self.request(f).json()['event_id'],event['event_id'])
        self.assertEqual(self.admin('SELECT resource_kind,version FROM qascp.resource_registry WHERE tenant_id=%s AND resource_id=%s',
                                   (f['tenant'],event['event_id'])),[('event',1)])
        audits=self.admin('SELECT actor_id,actor_type,action,outcome FROM qascp.event_audit WHERE correlation_id=%s ORDER BY action',
                          (event['correlation_id'],))
        self.assertEqual(len(audits),2);self.assertEqual(audits[1],(ACTOR,'user','event.materialize','succeeded'))
        self.assertTrue(audits[0][0].startswith('db:qascp_t_'));self.assertEqual(audits[0][1:],('workload','event.enqueue','succeeded'))
        document=self.admin('SELECT document FROM qascp.event_outbox_document WHERE tenant_id=%s AND document->>\'aggregate_id\'=%s',
                            (f['tenant'],event['event_id']))[0][0]
        jsonschema.Draft202012Validator(self.outbox,format_checker=jsonschema.FormatChecker()).validate(document)
        self.assertEqual(document['payload_digest'],event['observation_digest'])
        self.assertEqual(document['event_type'],'event.materialized')
        self.assertEqual(self.admin('SELECT projection_state FROM qascp.external_observation WHERE tenant_id=%s AND observation_id=%s',
                                   (f['tenant'],f['observation'])),[('pending',)])
        headers=self.helper().headers()
        self.assertEqual(self.lab.client.get('/api/v2/inventory/resources/'+event['event_id'],headers=headers).status_code,404)
        page=self.lab.client.get('/api/v2/inventory/sources/'+f['source']+'/resources',headers=headers)
        self.assertEqual(page.status_code,200,page.text)
        self.assertEqual({v['resource_id'] for v in page.json()['items']},{v['resource_id'] for v in f['bindings']})
        self.assertEqual(self.admin('SELECT count(*) FROM qascp.graph_claim'),[(0,)])

    def test_02_concurrent_replay_exact_resolution_and_distinct_observations(self):
        f=self.fixture()
        with ThreadPoolExecutor(max_workers=3) as executor:
            results=list(executor.map(lambda _:self.request(f,True),range(3)))
        self.assertEqual(sorted(r.status_code for r in results),[200,200,201],[r.text for r in results])
        self.assertEqual(len({r.json()['event_id'] for r in results}),1)
        wrong=self.request(f,True,{'schema_version':'0.1','resolution_id':str(uuid4())})
        self.assertEqual(wrong.status_code,409);self.assertNotIn('event_id',wrong.json())
        helper=self.helper();other=helper.intake(f['tenant'],f['connector'],f['subject'],
                   [{'kind':v['kind'],'source_id':v['source_id']} for v in f['bindings']])
        second={**f,'observation':other};resolved=helper.request(second,True)
        self.assertEqual(resolved.status_code,201,resolved.text);second['resolution']=resolved.json()['resolution_id']
        fresh=self.request(second,True);self.assertEqual(fresh.status_code,201,fresh.text)
        self.assertNotEqual(fresh.json()['event_id'],results[0].json()['event_id'])
        self.assertEqual(self.admin('SELECT count(*) FROM qascp.event_record WHERE tenant_id=%s AND connector_id=%s',
                                   (f['tenant'],f['connector'])),[(2,)])

    def test_03_unresolved_namespace_and_mfa_deny_before_data(self):
        f=self.fixture(resolved=False);before=self.counts()
        self.assertEqual(self.request(f,True).status_code,409)
        self.assertEqual(self.request(f).status_code,409)
        self.assertEqual(self.counts()[0:2],before[0:2])
        headers={'Authorization':'Bearer '+self.lab.issuer.token(sub=f['subject'],amr=[]),'X-Tenant-ID':f['tenant']}
        response=self.lab.client.get('/api/v2/observations/'+f['observation']+'/event',headers=headers)
        self.assertEqual(response.status_code,401)
        self.lab.operator.authorize_resolution(self.lab.admin,f['tenant'],f['connector'],ACTOR,f['source'],False,1)
        self.assertEqual(self.request(f).status_code,404)
        self.assertEqual(self.request(f,True).status_code,404)

    def test_04_current_connector_membership_registration_source_and_global_role(self):
        f=self.fixture();self.assertEqual(self.request(f,True).status_code,201)
        for table,where,params in (
            ('inventory_source','tenant_id=%s AND source_id=%s',(f['tenant'],f['source'])),
            ('connector_registration','tenant_id=%s AND connector_id=%s',(f['tenant'],f['connector'])),
            ('membership','tenant_id=%s AND actor_id=%s',(f['tenant'],f['actor'])),
            ('inventory_acl','tenant_id=%s AND source_id=%s AND actor_id=%s',(f['tenant'],f['source'],ACTOR))):
            self.admin('UPDATE qascp.'+table+' SET active=false WHERE '+where,params)
            try:
                for writing in (False,True):
                    response=self.request(f,writing);self.assertEqual(response.status_code,404,response.text)
                    self.assertNotIn('bindings',response.json());self.assertNotIn('event_id',response.json())
            finally: self.admin('UPDATE qascp.'+table+' SET active=true WHERE '+where,params)
        self.admin('UPDATE qascp.membership SET permissions=ARRAY[\'tenancy:read\'] WHERE tenant_id=%s AND actor_id=%s',(f['tenant'],ACTOR))
        try: self.assertEqual(self.request(f).status_code,403)
        finally: self.lab.operator.authorize_inventory(self.lab.admin,f['tenant'],ACTOR)
        self.assertEqual(self.request(f).status_code,200)

    def test_05_required_human_workload_audit_and_outbox_fail_atomically(self):
        for action in ('event.materialize','event.enqueue'):
            f=self.fixture();before=self.counts()
            self.admin("ALTER TABLE qascp.event_audit ADD CONSTRAINT synthetic_event_audit CHECK(action<>'"+action+"') NOT VALID")
            try: self.assertEqual(self.request(f,True).status_code,503)
            finally: self.admin('ALTER TABLE qascp.event_audit DROP CONSTRAINT synthetic_event_audit')
            self.assertEqual(self.counts(),before)
            self.assertEqual(self.request(f).status_code,409)
        f=self.fixture();before=self.counts()
        self.admin('ALTER TABLE qascp.event_record DISABLE TRIGGER capture_event_record')
        try: self.assertEqual(self.request(f,True).status_code,503)
        finally: self.admin('ALTER TABLE qascp.event_record ENABLE TRIGGER capture_event_record')
        self.assertEqual(self.counts(),before)
        self.assertEqual(self.request(f,True).status_code,201)

    def test_06_missing_resolution_links_never_return_partial_event(self):
        f=self.fixture();self.assertEqual(self.request(f,True).status_code,201)
        row=self.admin('DELETE FROM qascp.observation_resolution_link WHERE tenant_id=%s AND resolution_id=%s AND kind=\'asset\' RETURNING *',
                       (f['tenant'],f['resolution']))[0]
        try:
            self.assertEqual(self.request(f).status_code,503)
            self.assertEqual(self.request(f,True).status_code,503)
        finally: self.admin('INSERT INTO qascp.observation_resolution_link VALUES(%s,%s,%s,%s,%s,%s)',row)
        self.assertEqual(self.request(f).status_code,200)

    def test_07_two_tenants_rls_fk_immutable_privileges_and_metadata(self):
        a,b=self.fixture(),self.fixture(TENANTS[1])
        ea,eb=self.request(a,True),self.request(b,True)
        self.assertEqual((ea.status_code,eb.status_code),(201,201))
        self.assertEqual(self.request(a,tenant=TENANTS[1]).status_code,404)
        self.assertEqual(self.request(a,True,{'schema_version':'0.1','resolution_id':b['resolution']}).status_code,409)
        with psycopg.connect(self.lab.connections[TENANTS[0]]) as conn:
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[1],))
            self.assertEqual(conn.execute('SELECT * FROM qascp.event_record WHERE tenant_id=%s',(TENANTS[1],)).fetchall(),[])
            conn.rollback()
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[0],))
            for table in ('event_record','event_outbox','event_audit'):
                for statement in ('UPDATE qascp.'+table+' SET tenant_id=tenant_id','DELETE FROM qascp.'+table,'TRUNCATE qascp.'+table):
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        with conn.transaction(): conn.execute(statement)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction(): conn.execute('SELECT * FROM qascp.event_audit')
            # Even the tenant role with a valid A context cannot reference B's resolution.
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                with conn.transaction():
                    conn.execute('INSERT INTO qascp.event_record(tenant_id,resource_id,observation_id,resolution_id,connector_id,canonical_source_id,'
                                 'observation_digest,event_type,observed_at_text,human_audit_event_id,correlation_id,outbox_event_id) '
                                 'VALUES(%s,%s,%s,%s,%s,%s,%s,\'login.failed\',\'2026-12-06T00:00:00Z\',%s,%s,%s)',
                                 (a['tenant'],str(uuid4()),b['observation'],b['resolution'],b['connector'],b['source'],eb.json()['observation_digest'],
                                  str(uuid4()),str(uuid4()),str(uuid4())))
            conn.rollback()
        with psycopg.connect(self.lab.admin) as conn:
            conn.execute('SET ROLE qascp_metadata')
            for table in ('event_record','event_outbox','event_audit'):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction(): conn.execute('SELECT * FROM qascp.'+table)

    def test_08_deferred_event_domain_ownership_and_fixed_version(self):
        tenant=TENANTS[0]
        # A deferred commit rejection must also close the test connection when
        # the driver's context-manager exit raises before normal teardown.
        with closing(psycopg.connect(self.lab.connections[tenant])) as conn:
            with self.assertRaises(psycopg.errors.CheckViolation):
                with conn:
                    conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(tenant,))
                    conn.execute("INSERT INTO qascp.resource_registry VALUES(%s,%s,'event',1)",(tenant,str(uuid4())))
        f=self.fixture();result=self.request(f,True);self.assertEqual(result.status_code,201,result.text)
        with closing(psycopg.connect(self.lab.connections[tenant])) as conn:
            with self.assertRaises(psycopg.errors.CheckViolation):
                with conn:
                    conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(tenant,))
                    conn.execute('UPDATE qascp.resource_registry SET version=2 WHERE tenant_id=%s AND resource_id=%s',
                                 (tenant,result.json()['event_id']))
        self.assertEqual(self.request(f).status_code,200)

    def test_09_nonempty007_upgrade_preserves_old_domain_audit_and_permissions(self):
        lab=Lab.__new__(Lab);self.addCleanup(lab.close);lab.__init__(baseline_only=True)
        class Resources:
            def __init__(self,folder): self.folder=folder
            def joinpath(self,name): return self.folder
        with tempfile.TemporaryDirectory() as folder:
            for entry in files('qascp').joinpath('migrations').iterdir():
                if entry.name<'008': Path(folder,entry.name).write_bytes(entry.read_bytes())
            with patch('qascp.migrate.files',return_value=Resources(Path(folder))): migrate(lab.migrator)
        lab.operator.authorize_inventory(lab.admin,TENANTS[0],ACTOR)
        f=self.fixture(lab=lab)
        tables=('membership','resource_registry','asset_record','identity_record','source_binding','external_observation',
                'observation_outbox','intake_audit','canonical_source_map','observation_resolution','observation_resolution_link','resolution_audit')
        before={name:self.admin('SELECT * FROM qascp.'+name+' ORDER BY 1,2',lab=lab) for name in tables}
        history=self.admin('SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version',lab=lab)
        self.assertEqual(migrate(lab.migrator)['applied_versions'],['008_event_materialization.sql','009_event_projection.sql'])
        for name in tables: self.assertEqual(self.admin('SELECT * FROM qascp.'+name+' ORDER BY 1,2',lab=lab),before[name])
        self.assertEqual(self.admin('SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version',lab=lab)[:7],history)
        self.assertEqual(self.admin('SELECT count(*) FROM qascp.event_record',lab=lab),[(0,)])
        result=self.request(f,True,lab=lab);self.assertEqual(result.status_code,201,result.text)
        self.assertEqual(self.request(f,lab=lab).status_code,200)
        self.assertEqual(migrate(lab.migrator)['applied_versions'],[])

    def test_10_exact_opaque_keys_timestamp_evidence_and_correction_boundary(self):
        f=self.fixture(keys=('asset\x00🚀','identity\x00🚀'))
        helper=self.helper()
        value={'schema_version':'1.0','connector_id':f['connector'],'source_event_id':'event\x00🚀',
               'observed_at':'2026-12-06t03:04:05.123456789+03:00','event_type':'login.failed',
               'resources':[{'kind':v['kind'],'source_id':v['source_id']} for v in f['bindings']],
               'original_evidence_claim':{'authorized_reference':'https://unreachable.invalid/synthetic','claimed_sha256':'0'*64}}
        headers={'Authorization':'Bearer '+self.lab.issuer.token(sub=f['subject'],amr=[]),'X-Tenant-ID':f['tenant']}
        accepted=self.lab.client.post('/api/v2/observations',headers=headers,json=value)
        self.assertEqual(accepted.status_code,201,accepted.text);second={**f,'observation':accepted.json()['observation_id']}
        resolved=helper.request(second,True);self.assertEqual(resolved.status_code,201,resolved.text)
        second['resolution']=resolved.json()['resolution_id']
        event=self.request(second,True);self.assertEqual(event.status_code,201,event.text)
        self.assertEqual(event.json()['observed_at'],value['observed_at'])
        self.assertEqual(event.json()['bindings'],f['bindings']);self.assertEqual(event.json()['evidence_state'],'unavailable')
        value['source_event_id']='correction';value['corrects_source_event_id']='event\x00🚀'
        accepted=self.lab.client.post('/api/v2/observations',headers=headers,json=value)
        self.assertEqual(accepted.status_code,201,accepted.text);third={**f,'observation':accepted.json()['observation_id']}
        resolved=helper.request(third,True);self.assertEqual(resolved.status_code,201,resolved.text)
        third['resolution']=resolved.json()['resolution_id']
        self.assertEqual(self.request(third,True).status_code,409)
        self.assertEqual(self.request(third).status_code,409)

    def test_11_transport_profile_rejects_spoofed_fields_queries_and_large_body(self):
        f=self.fixture();path='/api/v2/observations/'+f['observation']+'/event';headers=self.helper().headers()
        command={'schema_version':'0.1','resolution_id':f['resolution'],'tenant_id':f['tenant']}
        self.assertEqual(self.request(f,True,command).status_code,422)
        self.assertEqual(self.lab.client.get(path+'?event_id=hidden',headers=headers).status_code,400)
        self.assertEqual(self.lab.client.post(path,headers={**headers,'Content-Type':'application/json'},content=b' '*4097).status_code,413)
        self.assertEqual(self.lab.client.post(path,headers={**headers,'Content-Type':'text/plain'},content=b'{}').status_code,400)
        self.assertEqual(self.lab.client.post(path,headers={**headers,'Content-Type':'application/json'},content=b'{"schema_version":"0.1","schema_version":"0.1"}').status_code,422)

    def test_12_authority_locks_order_read_before_completed_namespace_revoke(self):
        f=self.fixture();self.assertEqual(self.request(f,True).status_code,201)
        self.admin("CREATE FUNCTION qascp.synthetic_event_pause() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
                   "IF NEW.action='event.read' THEN PERFORM pg_advisory_xact_lock(51783229); END IF; RETURN NEW; END $$")
        self.admin('CREATE TRIGGER synthetic_event_pause BEFORE INSERT ON qascp.event_audit FOR EACH ROW EXECUTE FUNCTION qascp.synthetic_event_pause()')
        try:
            with psycopg.connect(self.lab.admin,autocommit=True) as blocker:
                blocker.execute('SELECT pg_advisory_lock(51783229)')
                try:
                    with ThreadPoolExecutor(max_workers=2) as executor:
                        read=executor.submit(self.request,f)
                        waiting=False
                        for _ in range(30):
                            waiting=bool(self.admin("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE 'INSERT INTO qascp.event_audit%%'")[0][0])
                            if waiting: break
                            time.sleep(0.01)
                        self.assertTrue(waiting)
                        revoke=executor.submit(self.lab.operator.authorize_resolution,self.lab.admin,f['tenant'],f['connector'],ACTOR,f['source'],False,1)
                        blocked=False
                        for _ in range(30):
                            blocked=bool(self.admin("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE 'SELECT version FROM qascp.connector_resolution_acl%%'")[0][0])
                            if blocked: break
                            time.sleep(0.01)
                        self.assertTrue(blocked);self.assertFalse(revoke.done())
                        blocker.execute('SELECT pg_advisory_unlock(51783229)')
                        self.assertEqual(read.result(timeout=5).status_code,200)
                        self.assertEqual(revoke.result(timeout=5)['version'],2)
                finally: blocker.execute('SELECT pg_advisory_unlock(51783229)')
            self.assertEqual(self.request(f).status_code,404)
            self.assertEqual(self.request(f,True).status_code,404)
        finally:
            self.admin('DROP TRIGGER synthetic_event_pause ON qascp.event_audit')
            self.admin('DROP FUNCTION qascp.synthetic_event_pause()')
