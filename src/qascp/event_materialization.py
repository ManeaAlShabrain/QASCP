"""T2 canonical domain materialization; no graph projection or consumer receipt."""
import json
from uuid import uuid4
from .observation_resolution import Resolution,ResolutionFault
from .resolution_commands import digest


class Events(Resolution):
    audit_table='event_audit'
    write_action='event.materialize'
    read_action='event.read'

    def operation(self,conn,tenant,actor,observation,audit,correlation,authority,command):
        connector,source,normalized,observation_digest,_=authority
        envelope=json.loads(normalized)
        if 'corrects_source_event_id' in envelope:
            raise ResolutionFault(409,'reconciliation_required')
        resolution=conn.execute('SELECT resolution_id::text,command_digest,binding_count FROM qascp.observation_resolution '
                                'WHERE tenant_id=%s AND observation_id=%s',(tenant,observation)).fetchone()
        if resolution is None:
            raise ResolutionFault(409,'unresolved_resources')
        if command is not None and command['resolution_id']!=resolution[0]:
            raise ResolutionFault(409,'conflict')
        chosen=self.saved(conn,tenant,resolution[0])
        expected={(ref['kind'],ref['source_id']) for ref in envelope['resources']}
        if (len(chosen)!=resolution[2] or digest(chosen)!=resolution[1]
                or {(item['kind'],item['source_id']) for item in chosen}!=expected):
            raise RuntimeError('Incomplete persisted resolution')
        self.resources(conn,tenant,source,chosen)
        # Same order as resolution: policy locks, resources, then serialization.
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('qascp.event:'+tenant+':'+observation,))
        row=conn.execute('SELECT resource_id::text,resolution_id::text,connector_id::text,canonical_source_id::text,'
                         'observation_digest,event_type,observed_at_text,outbox_event_id::text FROM qascp.event_record '
                         'WHERE tenant_id=%s AND observation_id=%s',(tenant,observation)).fetchone()
        created=False
        if row is None:
            if command is None:
                raise ResolutionFault(409,'not_materialized')
            event,outbox=str(uuid4()),str(uuid4())
            conn.execute("INSERT INTO qascp.resource_registry VALUES(%s,%s,'event',1)",(tenant,event))
            conn.execute('INSERT INTO qascp.event_record(tenant_id,resource_id,observation_id,resolution_id,connector_id,'
                         'canonical_source_id,observation_digest,event_type,observed_at_text,human_audit_event_id,correlation_id,outbox_event_id) '
                         'VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                         (tenant,event,observation,resolution[0],connector,source,observation_digest,
                          envelope['event_type'],envelope['observed_at'],audit,correlation,outbox))
            row=(event,resolution[0],connector,source,observation_digest,envelope['event_type'],envelope['observed_at'],outbox)
            created=True
        if row[1:7]!=(resolution[0],connector,source,observation_digest,envelope['event_type'],envelope['observed_at']):
            raise RuntimeError('Event provenance mismatch')
        registry=conn.execute('SELECT resource_kind,version FROM qascp.resource_registry WHERE tenant_id=%s AND resource_id=%s FOR SHARE',
                              (tenant,row[0])).fetchone()
        captured=conn.execute('SELECT event_id::text,payload_digest FROM qascp.event_outbox WHERE tenant_id=%s AND resource_id=%s',
                              (tenant,row[0])).fetchone()
        if registry!=('event',1) or captured!=(row[7],observation_digest):
            raise RuntimeError('Required event ownership or outbox missing')
        return {'schema_version':'0.1','tenant_id':tenant,'event_id':row[0],'observation_id':observation,
                'resolution_id':resolution[0],'connector_id':connector,'source_id':source,
                'observation_digest':observation_digest,'event_type':row[5],'observed_at':row[6],
                'binding_basis':'authorized_manual_mapping','bindings':chosen,'projection_state':'pending',
                'evidence_state':'unavailable','correlation_id':correlation},created
