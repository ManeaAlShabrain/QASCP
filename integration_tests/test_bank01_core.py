"""BANK-01 core: real installed component chain, two tenants and T3 crash/ack loss."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import unittest
from uuid import uuid4
import jsonschema
import psycopg
from support import ACTOR,Lab,ROOT,TENANTS

CASE_IDS=tuple('BK%02d'%n for n in range(1,7))
FIXTURE_VERSION='BANK01-P2-CORE.1'


class Bank01Core(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records=[]
        cls.addClassCleanup(cls.publish_report)
        cls.lab=Lab.__new__(Lab);cls.addClassCleanup(cls.lab.close);cls.lab.__init__()
        for tenant in TENANTS:
            cls.lab.operator.authorize_inventory(cls.lab.admin,tenant,ACTOR)
            cls.lab.operator.authorize_graph(cls.lab.admin,tenant,ACTOR,write=True)
        cls.page_schema=json.loads((ROOT/'contracts/qascp-2/graph/neighborhood-page.schema.json').read_text())
        cls.receipt_schema=json.loads((ROOT/'contracts/qascp-2/graph/consumer-receipt-v2.schema.json').read_text())

    @classmethod
    def publish_report(cls):
        wheels=list((ROOT/'.p2-dist').glob('*.whl'))
        report={'schema_version':'0.1','fixture_version':FIXTURE_VERSION,'scope':'internal-synthetic-bank01-core',
                'execution':{'source_revision':os.environ.get('GITHUB_SHA','unbound-local'),
                             'python':sys.version,'platform':sys.platform,'machine':platform.machine(),
                             'installed_version':metadata.version('qascp-foundation'),
                             'wheel_sha256':hashlib.sha256(wheels[0].read_bytes()).hexdigest() if len(wheels)==1 else None},
                'checks':cls.records,'uncompleted_cases':sorted(set(CASE_IDS)-{r['id'] for r in cls.records}),
                'limits':['Completed assertion groups only; the required unittest exit/gate separately controls success.',
                          'Synthetic manual declarations, entitlement and explicit confidence; no finding or evidence verification.',
                          'T3 client-process kill and stdout acknowledgment loss only; no T1/T2 process-crash or host/database-crash claim.',
                          'BA08 imports/corrections, BA09 rebuild, BA11 command center and full BANK-01/P2 acceptance remain pending.']}
        (ROOT/'.p2-bank01-evidence.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n')

    def record(self,case,**evidence):
        self.records.append({'id':case,'status':'assertions_passed','evidence':evidence})

    def admin(self,statement,params=()):
        with psycopg.connect(self.lab.admin) as conn:
            result=conn.execute(statement,params)
            return result.fetchall() if result.description else []

    def headers(self,tenant,subject='same-subject',connector=False):
        return {'Authorization':'Bearer '+self.lab.issuer.token(sub=subject,amr=[] if connector else ['pwd','mfa']),
                'X-Tenant-ID':tenant}

    def post(self,path,tenant,value,status=201,headers=None):
        response=self.lab.client.post(path,headers=headers or self.headers(tenant),json=value)
        self.assertEqual(response.status_code,status,response.text)
        self.assertEqual(response.headers['cache-control'],'no-store')
        return response.json()

    def prepare(self,tenant):
        source=self.post('/api/v2/inventory/sources',tenant,{'schema_version':'0.1','display_name':'BANK01 synthetic source'})['source_id']
        definitions=(('assistant','asset','bank01-assistant',{'resource_kind':'asset','asset_kind':'application','display_name':'Banking assistant','classification':'internal','criticality':'unknown'}),
                     ('database','asset','bank01-database',{'resource_kind':'asset','asset_kind':'database','display_name':'Customer records database','classification':'restricted','criticality':'unknown'}),
                     ('identity','identity','bank01-service',{'resource_kind':'identity','identity_kind':'service','issuer':'synthetic-bank-directory','subject':'assistant-service','display_name':'Assistant service','status':'unknown'}))
        resources={};bindings=[]
        for label,kind,key,definition in definitions:
            resource=self.post('/api/v2/inventory/sources/'+source+'/resources',tenant,
                               {'schema_version':'0.1','source_record_id':key,'resource':definition})['resource_id']
            resources[label]=resource;bindings.append({'kind':kind,'source_id':key,'resource_id':resource})
        claims=[]
        for relation,left,right,qualifier in (('runs_as','assistant','identity',None),('accesses','identity','database','entitlement')):
            command={'schema_version':'0.1','source_id':source,'source_claim_id':'bank01-'+relation,
                     'source_resource_id':resources[left],'target_resource_id':resources[right],'relation':relation,
                     'confidence':0.7,'observed_at':'2026-12-06T00:00:00Z','valid_from':'2026-12-06T00:00:00Z'}
            if qualifier: command['qualifier']=qualifier
            claims.append(self.post('/api/v2/graph/manual-claims',tenant,command)['claim_id'])
        connector,actor=str(uuid4()),str(uuid4());subject='bank01-connector-'+actor
        self.lab.operator.register_connector(self.lab.admin,tenant,connector,actor,self.lab.issuer.url,subject,True,0)
        self.lab.operator.authorize_resolution(self.lab.admin,tenant,connector,ACTOR,source,True,0)
        self.lab.operator.authorize_projection(self.lab.admin,tenant,connector,True,0)
        raw=json.dumps({'schema_version':'1.0','connector_id':connector,'source_event_id':'bank01-event-001',
                        'observed_at':'2026-12-06T00:00:00Z','event_type':'database.query.observed',
                        'resources':[{'kind':x['kind'],'source_id':x['source_id']} for x in bindings]},
                       sort_keys=True,separators=(',',':')).encode()
        headers={**self.headers(tenant,subject,True),'Content-Type':'application/json'}
        response=self.lab.client.post('/api/v2/observations',headers=headers,content=raw)
        self.assertEqual(response.status_code,201,response.text);receipt=response.json()
        self.assertEqual(receipt['received_payload_digest'],hashlib.sha256(raw).hexdigest())
        self.assertEqual(receipt['projection_state'],'pending')
        observation=receipt['observation_id']
        resolution=self.post('/api/v2/observations/'+observation+'/resolution',tenant,
                             {'schema_version':'0.1','bindings':bindings})['resolution_id']
        event=self.post('/api/v2/observations/'+observation+'/event',tenant,
                        {'schema_version':'0.1','resolution_id':resolution})
        self.assertEqual((event['projection_state'],event['evidence_state']),('pending','unavailable'))
        return {'tenant':tenant,'source':source,'resources':resources,'bindings':bindings,'claims':claims,'connector':connector,
                'connector_actor':actor,'subject':subject,'raw':raw,'headers':headers,'digest':receipt['received_payload_digest'],
                'observation':observation,'resolution':resolution,'event':event['event_id']}

    def graph(self,f,root=None,tenant=None,status=200):
        response=self.lab.client.get('/api/v2/graph/nodes/'+(root or f['resources']['assistant'])+'/neighbors?depth=2',
                                     headers=self.headers(tenant or f['tenant']))
        self.assertEqual(response.status_code,status,response.text)
        if status==200:
            jsonschema.Draft202012Validator(self.page_schema,format_checker=jsonschema.FormatChecker()).validate(response.json())
        return response.json()

    def config(self,f,folder):
        path=Path(folder)/'projector.json'
        path.write_text(json.dumps({'tenant_dsn':self.lab.connections[f['tenant']],
                                   'command':{'tenant_id':f['tenant'],'event_id':f['event'],'confidence':0.35}}))
        path.chmod(0o600)
        return {**os.environ,'QASCP_PROJECTOR_FILE':str(path)}

    def project(self,f,outcome='processed'):
        with tempfile.TemporaryDirectory() as folder:
            result=subprocess.run([str(Path(sys.executable).with_name('qascp-project-event'))],
                                  env=self.config(f,folder),capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        receipt=json.loads(result.stdout.strip().split('QASCP_PROJECTION_RECEIPT=')[1])
        jsonschema.Draft202012Validator(self.receipt_schema,format_checker=jsonschema.FormatChecker()).validate(receipt)
        if outcome is not None: self.assertEqual(receipt['outcome'],outcome)
        return receipt

    def trace(self,f,receipt):
        row=self.admin('SELECT o.payload_digest,o.original_audit_event_id::text,o.actor_id::text,r.audit_event_id::text,'
                       'e.human_audit_event_id::text,e.outbox_event_id::text,p.receipt_id::text,p.commit_position,'
                       'c.audit_event_id::text,c.consumer_workload_id FROM qascp.external_observation o '
                       'JOIN qascp.observation_resolution r ON r.tenant_id=o.tenant_id AND r.observation_id=o.observation_id '
                       'JOIN qascp.event_record e ON e.tenant_id=o.tenant_id AND e.observation_id=o.observation_id '
                       'JOIN qascp.event_projection p ON p.tenant_id=e.tenant_id AND p.resource_id=e.resource_id '
                       'JOIN qascp.projection_receipt c ON c.tenant_id=p.tenant_id AND c.receipt_id=p.receipt_id '
                       'WHERE o.tenant_id=%s AND o.observation_id=%s',(f['tenant'],f['observation']))
        self.assertEqual(len(row),1);row=row[0]
        self.assertEqual(row[0],f['digest']);self.assertEqual(row[2],f['connector_actor'])
        self.assertEqual((row[5],row[6],row[8]),(receipt['event_id'],receipt['receipt_id'],receipt['audit_event_id']))
        self.assertEqual(self.admin('SELECT actor_id,actor_type,action,outcome FROM qascp.intake_audit WHERE tenant_id=%s AND audit_event_id=%s',
                                   (f['tenant'],row[1])),[(f['connector_actor'],'connector','observation.accept','succeeded')])
        self.assertEqual(self.admin('SELECT actor_id,actor_type,action,outcome FROM qascp.resolution_audit WHERE tenant_id=%s AND audit_event_id=%s',
                                   (f['tenant'],row[3])),[(ACTOR,'user','resolution.write','succeeded')])
        self.assertEqual(self.admin('SELECT actor_id,actor_type,action,outcome FROM qascp.event_audit WHERE tenant_id=%s AND audit_event_id=%s',
                                   (f['tenant'],row[4])),[(ACTOR,'user','event.materialize','succeeded')])
        self.assertEqual(self.admin('SELECT actor_id,actor_type,action,outcome FROM qascp.graph_audit WHERE tenant_id=%s AND audit_event_id=%s',
                                   (f['tenant'],row[8])),[(row[9],'workload','graph.event.project','succeeded')])
        manual=self.admin('SELECT aggregate_id::text,observation_id::text,original_audit_event_id::text FROM qascp.outbox_event '
                          'WHERE tenant_id=%s AND aggregate_id=ANY(%s::uuid[]) ORDER BY aggregate_id',(f['tenant'],f['claims']))
        self.assertEqual({x[0] for x in manual},set(f['claims']))
        for _,_,audit in manual:
            self.assertEqual(self.admin('SELECT actor_id,actor_type,action,outcome FROM qascp.graph_audit WHERE tenant_id=%s AND audit_event_id=%s',
                                       (f['tenant'],audit)),[(ACTOR,'user','graph.manual.assert','succeeded')])
        return {'tenant_id':f['tenant'],'source_id':f['source'],'resource_ids':f['resources'],'manual_claim_ids':f['claims'],
                'observation_id':f['observation'],'payload_digest':row[0],'intake_audit_id':row[1],
                'resolution_id':f['resolution'],'resolution_audit_id':row[3],'event_id':f['event'],'event_audit_id':row[4],
                'notification_id':row[5],'processed_receipt_id':row[6],'graph_position':row[7],'projection_audit_id':row[8],
                'manual_claim_lineage':[{'claim_id':c,'manual_observation_id':o,'audit_id':a} for c,o,a in manual]}

    def state(self,f):
        return {'position':self.admin('SELECT commit_position FROM qascp.graph_state WHERE tenant_id=%s',(f['tenant'],))[0][0],
                'projections':self.admin('SELECT count(*) FROM qascp.event_projection WHERE tenant_id=%s AND resource_id=%s',(f['tenant'],f['event']))[0][0],
                'edges':self.admin('SELECT count(*) FROM qascp.event_projection_edge WHERE tenant_id=%s AND event_resource_id=%s',(f['tenant'],f['event']))[0][0],
                'receipts':self.admin('SELECT count(*) FROM qascp.projection_receipt c JOIN qascp.event_outbox e '
                                     'ON e.tenant_id=c.tenant_id AND e.event_id=c.event_id WHERE c.tenant_id=%s AND e.resource_id=%s',
                                     (f['tenant'],f['event']))[0][0]}

    def test_01_two_tenant_connected_scenario_and_complete_audit_trace(self):
        fixtures=[self.prepare(t) for t in TENANTS];traces=[]
        for f in fixtures:
            receipt=self.project(f);page=self.graph(f)
            self.assertEqual({n['id'] for n in page['nodes']},{*f['resources'].values(),f['event']})
            self.assertEqual(sorted(e['relation'] for e in page['edges']),['accesses','observed_on','observed_on','runs_as'])
            access=next(e for e in page['edges'] if e['relation']=='accesses');self.assertEqual(access['qualifier'],'entitlement')
            self.assertEqual(page['snapshot']['projection_state'],'unknown')
            self.assertEqual({n['kind'] for n in page['nodes']},{'asset','identity','event'})
            traces.append(self.trace(f,receipt))
        self.assertTrue(set(fixtures[0]['resources'].values()).isdisjoint(fixtures[1]['resources'].values()))
        self.record('BK01',traces=traces,graph_edges_per_tenant=4,graph_nodes_per_tenant=4)

    def test_02_cross_tenant_attempts_cannot_rewrite_connected_scenario(self):
        a,b=[self.prepare(t) for t in TENANTS];self.project(a);self.project(b)
        before=self.state(a)
        denied=self.graph(a,root=a['event'],tenant=b['tenant'],status=404)
        self.assertNotIn('nodes',denied);self.assertNotIn('edges',denied)
        response=self.lab.client.post('/api/v2/observations',headers={**a['headers'],'X-Tenant-ID':b['tenant']},content=a['raw'])
        self.assertEqual(response.status_code,403,response.text)
        command={'schema_version':'0.1','source_id':a['source'],'source_claim_id':'bank01-cross-tenant',
                 'source_resource_id':a['resources']['identity'],'target_resource_id':b['resources']['database'],
                 'relation':'accesses','qualifier':'entitlement','confidence':0.7,
                 'observed_at':'2026-12-06T00:00:00Z','valid_from':'2026-12-06T00:00:00Z'}
        self.post('/api/v2/graph/manual-claims',a['tenant'],command,status=404)
        self.post('/api/v2/observations/'+a['observation']+'/event',a['tenant'],
                  {'schema_version':'0.1','resolution_id':b['resolution']},status=409)
        self.assertEqual(self.state(a),before)
        self.assertTrue({n['id'] for n in self.graph(a)['nodes']}.isdisjoint({*b['resources'].values(),b['event']}))
        self.record('BK02',attempts=['foreign-root','foreign-tenant-intake','foreign-claim-endpoint','foreign-resolution'],state_unchanged=True)

    def test_03_concurrent_tenant_replay_and_shared_http_connections(self):
        fixtures=[self.prepare(t) for t in TENANTS];before={f['tenant']:self.state(f)['position'] for f in fixtures}
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda f:self.project(f,None),fixtures*2))
        for index,f in enumerate(fixtures):
            receipts=results[index::2];self.assertEqual(sorted(r['outcome'] for r in receipts),['duplicate','processed'])
            original=next(r for r in receipts if r['outcome']=='processed')
            duplicate=next(r for r in receipts if r['outcome']=='duplicate')
            self.assertEqual(duplicate['duplicate_of_receipt_id'],original['receipt_id'])
            self.assertEqual(self.state(f),{'position':before[f['tenant']]+1,'projections':1,'edges':2,'receipts':2})
            response=self.lab.client.post('/api/v2/observations',headers=f['headers'],content=f['raw'])
            self.assertEqual(response.status_code,200,response.text);self.assertEqual(response.json()['observation_id'],f['observation'])
        with ThreadPoolExecutor(max_workers=4) as pool:
            pages=list(pool.map(self.graph,fixtures*4))
        for index,page in enumerate(pages):
            f=fixtures[index%2]
            self.assertEqual({n['id'] for n in page['nodes']},{*f['resources'].values(),f['event']})
        self.record('BK03',tenants=2,concurrent_cli_attempts=4,processed_per_event=1,duplicate_per_event=1,interleaved_graph_reads=8)

    @staticmethod
    def stop(process):
        if process.poll() is None: process.kill()
        process.wait(timeout=10)
        for pipe in (process.stdout,process.stderr):
            if pipe and not pipe.closed: pipe.close()

    def test_04_real_projector_process_kill_before_commit_rolls_back_and_recovers(self):
        f=self.prepare(TENANTS[0]);before=self.state(f)
        self.admin("CREATE FUNCTION qascp.bank01_precommit_pause() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
                   "IF NEW.action='graph.event.project' AND NEW.outcome='succeeded' THEN PERFORM pg_advisory_xact_lock(51783317); END IF; RETURN NEW; END $$")
        self.admin('CREATE TRIGGER bank01_precommit_pause BEFORE INSERT ON qascp.graph_audit FOR EACH ROW EXECUTE FUNCTION qascp.bank01_precommit_pause()')
        process=None;backend=None
        try:
            with tempfile.TemporaryDirectory() as folder,psycopg.connect(self.lab.admin,autocommit=True) as blocker:
                blocker.execute('SELECT pg_advisory_lock(51783317)')
                try:
                    process=subprocess.Popen([str(Path(sys.executable).with_name('qascp-project-event'))],
                                             env=self.config(f,folder),stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                    for _ in range(60):
                        waiting=self.admin("SELECT pid FROM pg_stat_activity WHERE usename=%s AND wait_event_type='Lock' "
                                           "AND query LIKE 'INSERT INTO qascp.graph_audit%%'",('qascp_t_'+f['tenant'].replace('-',''),))
                        if waiting: backend=waiting[0][0];break
                        self.assertIsNone(process.poll());time.sleep(0.01)
                    self.assertIsNotNone(backend,'Real precommit SQL pause was not observed')
                    self.assertIsNone(process.poll());process.kill()
                    stdout,stderr=process.communicate(timeout=10)
                    self.assertLess(process.returncode,0);self.assertNotIn(b'QASCP_PROJECTION_RECEIPT=',stdout)
                finally: blocker.execute('SELECT pg_advisory_unlock(51783317)')
            for _ in range(60):
                if not self.admin('SELECT 1 FROM pg_stat_activity WHERE pid=%s',(backend,)): break
                time.sleep(0.02)
            self.assertEqual(self.admin('SELECT 1 FROM pg_stat_activity WHERE pid=%s',(backend,)),[])
            self.assertEqual(self.state(f),before)
        finally:
            if process: self.stop(process)
            self.admin('DROP TRIGGER bank01_precommit_pause ON qascp.graph_audit')
            self.admin('DROP FUNCTION qascp.bank01_precommit_pause()')
        processed=self.project(f);duplicate=self.project(f,'duplicate')
        self.assertEqual(duplicate['duplicate_of_receipt_id'],processed['receipt_id'])
        self.assertEqual(self.state(f)['position'],before['position']+1)
        self.record('BK04',sql_pause_observed=True,child_returncode=process.returncode,rollback_verified=True,
                    retry_receipt_id=processed['receipt_id'],duplicate_receipt_id=duplicate['receipt_id'])

    def test_05_real_acknowledgment_pipe_loss_after_commit_replays_duplicate(self):
        f=self.prepare(TENANTS[0]);before=self.state(f)
        with tempfile.TemporaryDirectory() as folder:
            process=subprocess.Popen([str(Path(sys.executable).with_name('qascp-project-event'))],env=self.config(f,folder),
                                     stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            try:
                process.stdout.close()  # The child can commit, but cannot deliver its CLI acknowledgment.
                process.wait(timeout=10);stderr=process.stderr.read()
                self.assertNotEqual(process.returncode,0);self.assertIn(b'BrokenPipeError',stderr)
            finally: self.stop(process)
        stored=self.admin("SELECT c.receipt_id::text FROM qascp.projection_receipt c JOIN qascp.event_outbox e "
                          "ON e.tenant_id=c.tenant_id AND e.event_id=c.event_id WHERE c.tenant_id=%s AND e.resource_id=%s AND c.outcome='processed'",
                          (f['tenant'],f['event']))
        self.assertEqual(len(stored),1)
        duplicate=self.project(f,'duplicate');self.assertEqual(duplicate['duplicate_of_receipt_id'],stored[0][0])
        self.assertEqual(self.state(f),{'position':before['position']+1,'projections':1,'edges':2,'receipts':2})
        self.assertEqual(len(self.graph(f)['edges']),4)
        self.record('BK05',ack_pipe_closed=True,child_returncode=process.returncode,processed_receipt_id=stored[0][0],
                    duplicate_receipt_id=duplicate['receipt_id'],single_position_advance=True)

    def test_06_revocation_and_restoration_preserve_scope_and_durable_lineage(self):
        f=self.prepare(TENANTS[0]);processed=self.project(f);before=self.state(f)
        self.lab.operator.authorize_resolution(self.lab.admin,f['tenant'],f['connector'],ACTOR,f['source'],False,1)
        page=self.graph(f);self.assertEqual({e['id'] for e in page['edges']},set(f['claims']))
        self.assertNotIn(f['event'],{n['id'] for n in page['nodes']})
        self.graph(f,root=f['event'],status=404)
        self.lab.operator.authorize_projection(self.lab.admin,f['tenant'],f['connector'],False,1)
        with tempfile.TemporaryDirectory() as folder:
            denied=subprocess.run([str(Path(sys.executable).with_name('qascp-project-event'))],env=self.config(f,folder),
                                  capture_output=True,text=True,timeout=10)
            self.assertNotEqual(denied.returncode,0);self.assertNotIn('QASCP_PROJECTION_RECEIPT=',denied.stdout)
        self.assertEqual(self.state(f),before)
        self.lab.operator.authorize_resolution(self.lab.admin,f['tenant'],f['connector'],ACTOR,f['source'],True,2)
        self.graph(f,root=f['event'],status=404)  # Human authority alone cannot restore a revoked workload scope.
        self.lab.operator.authorize_projection(self.lab.admin,f['tenant'],f['connector'],True,2)
        self.assertEqual(len(self.graph(f)['edges']),4)
        self.assertEqual(self.project(f,'duplicate')['duplicate_of_receipt_id'],processed['receipt_id'])
        self.record('BK06',human_and_workload_revocation=True,no_new_effect_while_denied=True,lineage_preserved=True)
