"""Controlled durable T3 CLI. Private SQL workload identity, never a broker."""
from datetime import timezone
import hashlib
import json
import os
from pathlib import Path
import time
from uuid import uuid4
import psycopg
from .config import strict_json,tls_dsn
from .database import BoundedConnection,configure_connection
from .observation_resolution import Resolution
from .projection_commands import command,source_time
from .resolution_commands import digest


def project(dsn,value):
    tls_dsn(dsn);value=command(value)
    tenant,event,confidence=value['tenant_id'],value['event_id'],value['confidence']
    result=None;denied=False
    with BoundedConnection.connect(dsn,autocommit=True,prepare_threshold=None,connect_timeout=3) as conn:
        conn.operation_deadline=time.monotonic()+5
        with conn.transaction():
            conn.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
            conn.execute("SET LOCAL statement_timeout='2500ms'")
            conn.execute("SET LOCAL lock_timeout='1000ms'")
            conn.execute("SET LOCAL idle_in_transaction_session_timeout='3000ms'")
            # Match the HTTP pool's restricted-role admission on every fresh
            # controlled connection, including flags, role membership and ownership.
            configure_connection(conn,tenant)
            identity=conn.execute('SELECT session_user,current_user,qascp_meta.bound_tenant()::text').fetchone()
            if identity!=("qascp_t_"+tenant.replace('-',''),"qascp_t_"+tenant.replace('-',''),tenant):
                raise ValueError('Authenticated tenant workload required')
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(tenant,))
            audit,correlation=str(uuid4()),str(uuid4())
            authority=conn.execute('SELECT connector_id::text,source_id::text,policy_version FROM qascp.lock_projection_event(%s,%s)',
                                   (tenant,event)).fetchone()
            version='controlled-projector:0.1'
            if authority is None:
                denied=True
            else:
                version+='.'+authority[2]
                result=_effects(conn,tenant,event,confidence,authority,audit,correlation,version,'db:'+identity[0])
            conn.execute('INSERT INTO qascp.graph_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,authorization_version,'
                         'action,resource_type,resource_id,outcome,correlation_id,payload_digest) '
                         "VALUES(%s,%s,'1.0',%s,'workload',%s,'graph.event.project','graph_node',%s,%s,%s,%s)",
                         (tenant,audit,'db:'+identity[0],version,event,'denied' if denied else 'succeeded',correlation,
                          hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()))
    if denied:
        raise ValueError('Projection unavailable under current authority')
    return result


def _effects(conn,tenant,event,confidence,authority,audit,correlation,version,workload):
    connector,source,_=authority
    row=conn.execute('SELECT observation_id::text,resolution_id::text,observation_digest,outbox_event_id::text,observed_at_text '
                     'FROM qascp.event_record WHERE tenant_id=%s AND resource_id=%s AND connector_id=%s AND canonical_source_id=%s',
                     (tenant,event,connector,source)).fetchone()
    if row is None:
        raise RuntimeError('Required canonical event missing')
    observation,resolution,observation_digest,notification,stamp=row
    envelope=conn.execute('SELECT normalized_text FROM qascp.external_observation WHERE tenant_id=%s AND observation_id=%s AND payload_digest=%s',
                          (tenant,observation,observation_digest)).fetchone()
    prior_resolution=conn.execute('SELECT command_digest,binding_count FROM qascp.observation_resolution WHERE tenant_id=%s AND resolution_id=%s',
                                  (tenant,resolution)).fetchone()
    items=Resolution.saved(conn,tenant,resolution)
    if (envelope is None or prior_resolution is None or len(items)!=prior_resolution[1] or digest(items)!=prior_resolution[0]
            or {(x['kind'],x['source_id']) for x in items}!={(x['kind'],x['source_id']) for x in json.loads(envelope[0])['resources']}):
        raise RuntimeError('Required complete resolution missing')
    Resolution.resources(conn,tenant,source,items)
    resources=sorted({x['resource_id'] for x in items if x['kind']=='asset'})
    if not resources:
        raise ValueError('Asset reference required for observed_on')
    valid=source_time(stamp)
    conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('qascp.projection:'+tenant+':'+event,))
    existing=conn.execute('SELECT receipt_id::text,confidence,edge_count FROM qascp.event_projection WHERE tenant_id=%s AND resource_id=%s',
                          (tenant,event)).fetchone()
    receipt,now=str(uuid4()),conn.execute('SELECT clock_timestamp()').fetchone()[0].astimezone(timezone.utc)
    if valid>now:
        raise ValueError('Future source instant requires reconciliation')
    if existing:
        if existing[1]!=confidence:
            raise ValueError('Changed confidence requires reconciliation')
        targets=conn.execute('SELECT target_id::text FROM qascp.event_projection_edge WHERE tenant_id=%s AND event_resource_id=%s ORDER BY target_id',
                             (tenant,event)).fetchall()
        if [x[0] for x in targets]!=resources or len(targets)!=existing[2]:
            raise RuntimeError('Required projection effects missing')
        outcome,duplicate='duplicate',existing[0]
    else:
        # Global graph position serializes manual assertions and event projection.
        state=conn.execute('INSERT INTO qascp.graph_state VALUES(%s,%s,1,%s) ON CONFLICT(tenant_id) DO UPDATE '
                           'SET commit_position=graph_state.commit_position+1,last_audit_event_id=EXCLUDED.last_audit_event_id '
                           'RETURNING generation_id::text,commit_position',(tenant,str(uuid4()),audit)).fetchone()
        # Knowledge time follows serialization, not an earlier source timestamp.
        now=conn.execute('SELECT clock_timestamp()').fetchone()[0].astimezone(timezone.utc)
        conn.execute('INSERT INTO qascp.event_projection(tenant_id,resource_id,notification_id,resolution_id,connector_id,canonical_source_id,'
                     'observation_id,observation_digest,generation_id,commit_position,receipt_id,confidence,valid_from,recorded_at,edge_count) '
                     'VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                     (tenant,event,notification,resolution,connector,source,observation,observation_digest,*state,receipt,confidence,valid,now,len(resources)))
        for resource in resources:
            conn.execute('INSERT INTO qascp.event_projection_edge VALUES(%s,%s,%s,%s,%s,\'asset\')',
                         (tenant,str(uuid4()),event,resolution,resource))
        outcome,duplicate='processed',None
    conn.execute('INSERT INTO qascp.projection_receipt VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                 (tenant,receipt,notification,workload,version,outcome,duplicate,audit,now,correlation))
    result=conn.execute('SELECT document FROM qascp.projection_receipt_document WHERE tenant_id=%s AND receipt_id=%s',
                        (tenant,receipt)).fetchone()
    if result is None:
        raise RuntimeError('Required receipt missing')
    return result[0]


def main():
    try:
        path=Path(os.environ['QASCP_PROJECTOR_FILE'])
        if path.is_symlink() or path.stat().st_size>65536 or (os.name=='posix' and path.stat().st_mode&0o077):
            raise ValueError('Private bounded projector file required')
        value=strict_json(path.read_bytes())
        if type(value) is not dict or set(value)!={'tenant_dsn','command'}:
            raise ValueError('Invalid projector configuration')
        result=project(value['tenant_dsn'],value['command'])
    except Exception:
        raise SystemExit('Projection failed; inspect through restricted operator channel') from None
    print('QASCP_PROJECTION_RECEIPT='+json.dumps(result,sort_keys=True))


if __name__=='__main__':
    main()
