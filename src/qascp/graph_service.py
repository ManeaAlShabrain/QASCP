"""Current source-authorized manual graph, persisted snapshots and atomic audit."""
from datetime import timedelta, timezone
import hashlib
import json
import time
from uuid import uuid4
from psycopg.errors import ProgramLimitExceeded
from .database import AccessDenied
from .graph_commands import split_cursor
from .graph_core import Edge,GraphBudgetExceeded,GraphError,GraphUnavailable,Node,Scope,Snapshot,neighborhood
from .graph_cursor import CursorKeys
from .graph_snapshot_db import PostgresSnapshots
from .inventory import Inventory,InventoryFault

class GraphFault(Exception):
    def __init__(self,status,code):
        super().__init__(code)
        self.status,self.code=status,code

def utc(value):
    return value.astimezone(timezone.utc)

class Graph:
    def __init__(self,tenancy):
        self.tenancy=tenancy
        self.keys=CursorKeys()
        self.storage=PostgresSnapshots()

    def run(self,tenant,identity,permission,action,target_type,target,correlation,operation,digest=None):
        pool=self.tenancy.pools.get(tenant)
        if pool is None:
            raise AccessDenied()
        failure,result=None,None
        with pool.connection(timeout=3) as conn:
            conn.operation_deadline=time.monotonic()+5
            with conn.transaction():
                conn.execute("SET LOCAL statement_timeout='2500ms'")
                conn.execute("SET LOCAL lock_timeout='1000ms'")
                conn.execute("SET LOCAL idle_in_transaction_session_timeout='3000ms'")
                conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(tenant,))
                conn.execute("SELECT set_config('qascp.snapshot_correlation',%s,true)",(correlation,))
                row=conn.execute("SELECT actor_id::text,actor_type,active,authorization_version,permissions "
                                 "FROM qascp.lock_membership(%s,%s,%s)",(tenant,identity.issuer,identity.subject)).fetchone()
                if row is None:
                    raise AccessDenied()
                actor,actor_type,active,version,permissions=row
                event=str(uuid4())
                context={"tenant":tenant,"actor":actor,"version":version,"permissions":permissions,
                         "event":event,"correlation":correlation,"policy":None}
                if actor_type!="user" or not active or permission not in permissions:
                    failure=AccessDenied()
                else:
                    try:
                        with conn.transaction():
                            result=operation(conn,context)
                    except (GraphFault,InventoryFault) as exc:
                        failure=GraphFault(exc.status,exc.code)
                    except GraphUnavailable:
                        failure=GraphFault(409,"restart_query")
                    except (GraphBudgetExceeded,ProgramLimitExceeded):
                        failure=GraphFault(429,"capacity_unavailable")
                if isinstance(result,dict) and "claim_id" in result:
                    target_type,target="graph_claim",result["claim_id"]
                reason="forbidden" if isinstance(failure,AccessDenied) else failure.code if failure else None
                conn.execute("INSERT INTO qascp.graph_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,"
                             "authorization_version,action,resource_type,resource_id,outcome,correlation_id,"
                             "reason_code,input_version,payload_digest) VALUES (%s,%s,'1.0',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                             (tenant,event,actor,actor_type,str(version),action,target_type,target,
                              "denied" if failure else "succeeded",correlation,reason,context["policy"],digest))
        # Commit precedes both success and a known-member denial response.
        if failure:
            raise failure
        return result

    @staticmethod
    def policy(conn,context):
        rows=conn.execute("SELECT s.source_id::text,s.version,a.version,a.permissions FROM qascp.inventory_source s "
                          "JOIN qascp.inventory_acl a USING(tenant_id,source_id) WHERE s.tenant_id=%s "
                          "AND a.actor_id=%s AND s.active AND a.active AND 'read'=ANY(a.permissions) "
                          "ORDER BY s.source_id LIMIT 10002 FOR SHARE OF s,a",(context["tenant"],context["actor"])).fetchall()
        if len(rows)>10001:
            raise GraphBudgetExceeded("Policy input bound exceeded")
        # Explicit older-schema support for the existing manual producer during
        # upgrade. Partial/inconsistent new storage fails closed, never empty.
        capability=conn.execute("SELECT to_regclass('qascp.event_projection'),"
                                "to_regprocedure('qascp.lock_event_graph_scopes(uuid,uuid)')").fetchone()
        if (capability[0] is None)!=(capability[1] is None):
            raise GraphError("Incomplete event graph storage")
        event_scopes=(conn.execute("SELECT connector_id::text,source_id::text,policy_version "
                                   "FROM qascp.lock_event_graph_scopes(%s,%s)",(context["tenant"],context["actor"])).fetchall()
                      if capability[0] is not None else [])
        if len(event_scopes)>10001:
            raise GraphBudgetExceeded("Event policy input bound exceeded")
        context["event_connectors"]=[r[0] for r in event_scopes]
        material={"actor":context["actor"],"version":context["version"],"permissions":sorted(context["permissions"]),
                  "sources":[[r[0],r[1],r[2],sorted(r[3])] for r in rows]}
        if capability[0] is not None:
            material["event_scopes"]=event_scopes
        digest=hashlib.sha256(json.dumps(material,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        context["policy"]=digest
        return Scope(context["tenant"],context["actor"],digest),[r[0] for r in rows]

    @staticmethod
    def resources(conn,tenant,sources,connectors=()):
        rows=conn.execute("SELECT r.resource_id::text,r.resource_kind FROM qascp.resource_registry r "
                          "JOIN qascp.source_binding b USING(tenant_id,resource_id,resource_kind) "
                          "WHERE r.tenant_id=%s AND b.source_id=ANY(%s::uuid[]) "
                          "ORDER BY r.resource_id LIMIT 10002 FOR SHARE OF r,b",(tenant,sources)).fetchall()
        if len(rows)>10001:
            raise GraphBudgetExceeded("Visible node bound exceeded")
        if not connectors:
            return tuple(Node(*r) for r in rows)
        projected=conn.execute("SELECT p.resource_id::text,'event' FROM qascp.event_projection p "
                               "JOIN qascp.resource_registry r ON r.tenant_id=p.tenant_id AND r.resource_id=p.resource_id AND r.resource_kind='event' "
                               "WHERE p.tenant_id=%s AND p.connector_id=ANY(%s::uuid[]) ORDER BY p.resource_id LIMIT 10002",
                               (tenant,list(connectors))).fetchall()
        if len(rows)+len(projected)>10001:
            raise GraphBudgetExceeded("Visible node bound exceeded")
        return tuple(Node(*r) for r in rows+projected)

    @staticmethod
    def claims(conn,tenant,sources,cutoff,ids=None,connectors=()):
        selected=" AND c.claim_id=ANY(%s::uuid[])" if ids is not None else ""
        params=[tenant,sources,sources,sources,cutoff]
        if ids is not None:
            params.append(ids)
        rows=conn.execute("SELECT c.claim_id::text,c.source_id::text,c.target_id::text,c.relation,c.observation_id::text,"
                          "c.confidence,c.valid_from,c.recorded_at,c.qualifier,c.valid_to "
                          "FROM qascp.graph_claim c JOIN qascp.graph_manual_observation o "
                          "ON o.tenant_id=c.tenant_id AND o.source_id=c.provenance_source_id AND o.observation_id=c.observation_id "
                          "JOIN qascp.source_binding bs ON bs.tenant_id=c.tenant_id AND bs.resource_id=c.source_id "
                          "JOIN qascp.source_binding bt ON bt.tenant_id=c.tenant_id AND bt.resource_id=c.target_id "
                          "WHERE c.tenant_id=%s AND o.source_id=ANY(%s::uuid[]) AND bs.source_id=ANY(%s::uuid[]) "
                          "AND bt.source_id=ANY(%s::uuid[]) AND c.recorded_at<=%s"+selected+
                          " ORDER BY c.claim_id LIMIT 50001",params).fetchall()
        if len(rows)>50000:
            raise GraphBudgetExceeded("Visible claim bound exceeded")
        manual=tuple(Edge(*r[:6],utc(r[6]),utc(r[7]),r[8],utc(r[9]) if r[9] else None) for r in rows)
        if not connectors:
            return manual
        headers=conn.execute("SELECT p.resource_id::text,p.edge_count,"
                             "(SELECT array_agg(DISTINCT l.resource_id ORDER BY l.resource_id) FROM qascp.observation_resolution_link l "
                             " WHERE l.tenant_id=p.tenant_id AND l.resolution_id=p.resolution_id AND l.kind='asset'),"
                             "(SELECT array_agg(e.target_id ORDER BY e.target_id) FROM qascp.event_projection_edge e "
                             " WHERE e.tenant_id=p.tenant_id AND e.event_resource_id=p.resource_id) "
                             "FROM qascp.event_projection p WHERE p.tenant_id=%s AND p.connector_id=ANY(%s::uuid[]) "
                             "AND p.recorded_at<=%s ORDER BY p.resource_id LIMIT 10002",(tenant,list(connectors),cutoff)).fetchall()
        if len(headers)>10001:
            raise GraphBudgetExceeded("Projection input bound exceeded")
        if any(expected is None or expected!=actual or len(actual)!=count for _,count,expected,actual in headers):
            raise GraphError("Incomplete durable event projection")
        params=[tenant,list(connectors),cutoff]
        selected=" AND e.edge_id=ANY(%s::uuid[])" if ids is not None else ""
        if ids is not None:
            params.append(ids)
        projected=conn.execute("SELECT e.edge_id::text,p.resource_id::text,e.target_id::text,'observed_on',p.observation_id::text,"
                               "p.confidence,p.valid_from,p.recorded_at FROM qascp.event_projection_edge e "
                               "JOIN qascp.event_projection p ON p.tenant_id=e.tenant_id AND p.resource_id=e.event_resource_id "
                               "WHERE p.tenant_id=%s AND p.connector_id=ANY(%s::uuid[]) AND p.recorded_at<=%s"+selected+
                               " ORDER BY e.edge_id LIMIT 50001",params).fetchall()
        if len(manual)+len(projected)>50000:
            raise GraphBudgetExceeded("Visible claim bound exceeded")
        return manual+tuple(Edge(*r[:6],utc(r[6]),utc(r[7])) for r in projected)

    def assert_manual(self,tenant,identity,value,raw,correlation):
        digest=hashlib.sha256(raw).hexdigest()
        def operation(conn,context):
            _,sources=self.policy(conn,context)
            Inventory.source(conn,tenant,value["source_id"],context["actor"],"write",mutation=True)
            if value["source_id"] not in sources:
                raise GraphFault(404,"not_found")
            wanted=[value["source_resource_id"],value["target_resource_id"]]
            rows=conn.execute("SELECT r.resource_id::text,r.resource_kind FROM qascp.resource_registry r "
                              "JOIN qascp.source_binding b USING(tenant_id,resource_id,resource_kind) "
                              "WHERE r.tenant_id=%s AND r.resource_id=ANY(%s::uuid[]) AND b.source_id=ANY(%s::uuid[]) "
                              "ORDER BY r.resource_id FOR SHARE OF r,b",(tenant,wanted,sources)).fetchall()
            kinds=dict(rows)
            if any(i not in kinds for i in wanted):
                raise GraphFault(404,"not_found")
            pairs={"owns":("identity","asset"),"runs_as":("asset","identity"),"accesses":("identity","asset")}
            if (kinds[wanted[0]],kinds[wanted[1]])!=pairs[value["relation"]]:
                raise GraphFault(400,"invalid_request")
            now=utc(conn.execute("SELECT clock_timestamp()").fetchone()[0])
            if value["observed_at"]>now:
                raise GraphFault(400,"invalid_request")
            observation,claim=str(uuid4()),str(uuid4())
            saved=conn.execute("INSERT INTO qascp.graph_manual_observation(tenant_id,observation_id,source_id,actor_id,"
                               "source_claim_id,observed_at,recorded_at,payload_digest,payload_octets,first_audit_event_id) "
                               "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING observation_id",
                               (tenant,observation,value["source_id"],context["actor"],value["source_claim_id"],
                                value["observed_at"],now,digest,raw,context["event"])).fetchone()
            replayed=saved is None
            if replayed:
                previous=conn.execute("SELECT o.observation_id::text,o.payload_digest,c.claim_id::text "
                                      "FROM qascp.graph_manual_observation o JOIN qascp.graph_claim c "
                                      "ON c.tenant_id=o.tenant_id AND c.observation_id=o.observation_id "
                                      "WHERE o.tenant_id=%s AND o.source_id=%s AND o.source_claim_id=%s",
                                      (tenant,value["source_id"],value["source_claim_id"])).fetchone()
                if previous is None:
                    raise GraphError("Incomplete persisted manual claim")
                observation,previous_digest,claim=previous
                if previous_digest!=digest:
                    raise GraphFault(409,"conflict")
            else:
                conn.execute("INSERT INTO qascp.graph_claim VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                             (tenant,claim,value["source_id"],observation,wanted[0],kinds[wanted[0]],wanted[1],kinds[wanted[1]],
                              value["relation"],value.get("qualifier"),value["confidence"],value["valid_from"],value["valid_to"],now))
                captured=conn.execute("SELECT event_id FROM qascp.outbox_event WHERE tenant_id=%s "
                                      "AND aggregate_id=%s AND observation_id=%s AND payload_digest=%s "
                                      "AND original_audit_event_id=%s AND correlation_id=%s",
                                      (tenant,claim,observation,digest,context["event"],correlation)).fetchone()
                if captured is None:
                    raise GraphError("Required outbox capture is missing")
                conn.execute("INSERT INTO qascp.graph_state VALUES (%s,%s,1,%s) ON CONFLICT(tenant_id) DO UPDATE "
                             "SET commit_position=graph_state.commit_position+1,last_audit_event_id=EXCLUDED.last_audit_event_id",
                             (tenant,str(uuid4()),context["event"]))
            return {"schema_version":"0.1","tenant_id":tenant,"source_id":value["source_id"],"claim_id":claim,
                    "observation_id":observation,"received_payload_digest":digest,"evidence_kind":"manual_declaration",
                    "original_evidence_status":"not_claimed","replayed":replayed,"correlation_id":correlation}
        return self.run(tenant,identity,"graph:write","graph.manual.assert","graph_source",value["source_id"],
                        correlation,operation,digest)

    def read(self,tenant,identity,query,token,correlation):
        def operation(conn,context):
            scope,sources=self.policy(conn,context)
            if token is None:
                # An audited zero-position metadata bootstrap keeps availability
                # independent of whether inaccessible sources contain any facts.
                # Its deferred FK binds the actual successful human read audit;
                # it creates no observation/claim. Generation stays stable when
                # the first real writer advances zero to one.
                conn.execute("INSERT INTO qascp.graph_state VALUES (%s,%s,0,%s) "
                             "ON CONFLICT(tenant_id) DO NOTHING",(tenant,str(uuid4()),context["event"]))
                state=conn.execute("SELECT generation_id::text,commit_position FROM qascp.graph_state "
                                   "WHERE tenant_id=%s FOR SHARE",(tenant,)).fetchone()
                if state is None:
                    raise GraphError("Missing graph state after initialization")
            nodes=self.resources(conn,tenant,sources,context["event_connectors"])
            if query.root_id not in {n.id for n in nodes}:
                raise GraphFault(404,"not_found")
            if token is None:
                cutoff=utc(conn.execute("SELECT clock_timestamp()").fetchone()[0])
                edges=self.claims(conn,tenant,sources,cutoff,connectors=context["event_connectors"])
                snapshot=Snapshot(scope,str(uuid4()),state[0],"manual:"+str(state[1]),cutoff,cutoff,
                                  cutoff+timedelta(seconds=300),nodes,edges)
                after=None
            else:
                snapshot_id,inner=split_cursor(token)
                snapshot=self.storage.load(conn,snapshot_id,scope,correlation)
                if snapshot is None:
                    raise GraphUnavailable("Restart authorized snapshot")
                after=self.keys.verify(inner,snapshot,query,scope)
                edges=self.claims(conn,tenant,sources,snapshot.knowledge_cutoff,[e.id for e in snapshot.edges],context["event_connectors"])
                current={e.id:e for e in edges}
                if any(current.get(e.id)!=e for e in snapshot.edges) or not set(snapshot.nodes)<=set(nodes):
                    raise GraphUnavailable("Restart authorized snapshot")
            now=utc(conn.execute("SELECT clock_timestamp()").fetchone()[0])
            page,last=neighborhood(snapshot,query,scope,{n.id for n in nodes},{e.id for e in edges},
                                   {e.observation_id for e in edges},now,after=after)
            if last is not None:
                if token is None:
                    self.storage.save(conn,snapshot,scope,correlation)
                cursor=snapshot.snapshot_id+"~"+self.keys.issue(snapshot,query,scope,last)
                if len(cursor)>4096:
                    raise GraphError("Opaque cursor limit exceeded")
                page["next_cursor"]=cursor
            return page
        return self.run(tenant,identity,"graph:read","graph.neighborhood.read","graph_node",query.root_id,
                        correlation,operation)
