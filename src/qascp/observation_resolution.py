"""Current-authorized human source declarations, not a projection consumer."""
import json
import time
from uuid import uuid4
from .database import AccessDenied
from .resolution_commands import digest


class ResolutionFault(Exception):
    def __init__(self,status,code):
        super().__init__(code)
        self.status,self.code=status,code


class Resolution:
    audit_table="resolution_audit"
    write_action="resolution.write"
    read_action="resolution.read"

    def __init__(self,tenancy):
        self.tenancy=tenancy

    def run(self,tenant,identity,observation,correlation,items=None):
        pool=self.tenancy.pools.get(tenant)
        if pool is None:
            raise AccessDenied()
        result,failure=None,None
        command_digest=digest(items) if items is not None else None
        action=self.write_action if items is not None else self.read_action
        with pool.connection(timeout=3) as conn:
            conn.operation_deadline=time.monotonic()+5
            with conn.transaction():
                conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                conn.execute("SET LOCAL statement_timeout='2500ms'")
                conn.execute("SET LOCAL lock_timeout='1000ms'")
                conn.execute("SET LOCAL idle_in_transaction_session_timeout='3000ms'")
                conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(tenant,))
                member=conn.execute("SELECT actor_id::text,actor_type,active,authorization_version,permissions "
                                    "FROM qascp.lock_membership(%s,%s,%s)",(tenant,identity.issuer,identity.subject)).fetchone()
                if member is None:
                    raise AccessDenied()
                actor,kind,active,version,permissions=member
                audit=str(uuid4())
                if not active or kind!="user" or "inventory:write" not in permissions:
                    failure=ResolutionFault(403,"forbidden")
                else:
                    try:
                        with conn.transaction():
                            authority=conn.execute("SELECT connector_id::text,canonical_source_id::text,normalized_text,"
                                                   "payload_digest,policy_version FROM qascp.lock_resolution_observation(%s,%s,%s)",
                                                   (tenant,observation,actor)).fetchone()
                            if authority is None:
                                raise ResolutionFault(404,"not_found")
                            version=str(version)+"."+authority[4]
                            result=self.operation(conn,tenant,actor,observation,audit,correlation,authority,items)
                    except ResolutionFault as exc:
                        failure=exc
                # Table/action identifiers are fixed class constants, never request values.
                conn.execute(f"INSERT INTO qascp.{self.audit_table}(tenant_id,audit_event_id,schema_version,actor_id,actor_type,"
                             "authorization_version,action,resource_type,resource_id,outcome,correlation_id,payload_digest) "
                             "VALUES(%s,%s,'1.0',%s,%s,%s,%s,'observation',%s,%s,%s,%s)",
                             (tenant,audit,actor,kind,str(version),action,observation,
                              "denied" if failure else "succeeded",correlation,command_digest))
        if failure:
            raise failure
        return result

    @staticmethod
    def resources(conn,tenant,source,items):
        wanted={item["resource_id"]:item["kind"] for item in items}
        if len(wanted)>100:
            raise ResolutionFault(422,"invalid_binding")
        rows=conn.execute("SELECT r.resource_id::text,r.resource_kind FROM qascp.resource_registry r "
                          "JOIN qascp.source_binding b USING(tenant_id,resource_id,resource_kind) "
                          "WHERE r.tenant_id=%s AND b.source_id=%s AND r.resource_id=ANY(%s::uuid[]) "
                          "ORDER BY r.resource_id FOR SHARE OF r,b",(tenant,source,list(wanted))).fetchall()
        found=dict(rows)
        if any(found.get(item["resource_id"])!=item["kind"] for item in items):
            raise ResolutionFault(404,"not_found")

    @staticmethod
    def saved(conn,tenant,resolution):
        rows=conn.execute("SELECT kind,source_key,resource_id::text FROM qascp.observation_resolution_link "
                          "WHERE tenant_id=%s AND resolution_id=%s ORDER BY kind,source_key",(tenant,resolution)).fetchall()
        return [{"kind":kind,"source_id":bytes(key).decode("utf-8"),"resource_id":resource} for kind,key,resource in rows]

    def operation(self,conn,tenant,actor,observation,audit,correlation,authority,items):
        connector,source,normalized,observation_digest,_=authority
        prior=conn.execute("SELECT resolution_id::text,command_digest,binding_count FROM qascp.observation_resolution "
                           "WHERE tenant_id=%s AND observation_id=%s",(tenant,observation)).fetchone()
        if items is None:
            if prior is None:
                raise ResolutionFault(409,"unresolved_resources")
            chosen=self.saved(conn,tenant,prior[0])
            if len(chosen)!=prior[2] or digest(chosen)!=prior[1]:
                raise RuntimeError("Incomplete persisted resolution")
            self.resources(conn,tenant,source,chosen)
            resolution=prior[0]
            created=False
        else:
            envelope=json.loads(normalized)
            expected={(ref["kind"],ref["source_id"]) for ref in envelope["resources"]}
            if {(item["kind"],item["source_id"]) for item in items}!=expected:
                raise ResolutionFault(409,"unresolved_resources")
            self.resources(conn,tenant,source,items)
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",("qascp.resolution:"+tenant+":"+connector,))
            # Refresh after serialization under READ COMMITTED; no stale count/replay snapshot.
            prior=conn.execute("SELECT resolution_id::text,command_digest,binding_count FROM qascp.observation_resolution "
                               "WHERE tenant_id=%s AND observation_id=%s",(tenant,observation)).fetchone()
            if prior:
                if prior[1]!=digest(items):
                    raise ResolutionFault(409,"conflict")
                chosen=self.saved(conn,tenant,prior[0])
                if len(chosen)!=prior[2] or chosen!=items:
                    raise RuntimeError("Incomplete persisted resolution")
                resolution,created=prior[0],False
            else:
                for item in items:
                    key=item["source_id"].encode("utf-8")
                    existing=conn.execute("SELECT resource_id::text FROM qascp.canonical_source_map "
                                          "WHERE tenant_id=%s AND connector_id=%s AND kind=%s AND source_key=%s",
                                          (tenant,connector,item["kind"],key)).fetchone()
                    if existing and existing[0]!=item["resource_id"]:
                        raise ResolutionFault(409,"conflict")
                    if not existing:
                        conn.execute("INSERT INTO qascp.canonical_source_map VALUES(%s,%s,%s,%s,%s,%s)",
                                     (tenant,connector,item["kind"],key,source,item["resource_id"]))
                resolution,created=str(uuid4()),True
                conn.execute("INSERT INTO qascp.observation_resolution(tenant_id,resolution_id,observation_id,connector_id,"
                             "observation_digest,command_digest,binding_count,actor_id,audit_event_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                             (tenant,resolution,observation,connector,observation_digest,digest(items),len(items),actor,audit))
                for item in items:
                    conn.execute("INSERT INTO qascp.observation_resolution_link VALUES(%s,%s,%s,%s,%s,%s)",
                                 (tenant,resolution,connector,item["kind"],item["source_id"].encode("utf-8"),item["resource_id"]))
                chosen=self.saved(conn,tenant,resolution)
                if chosen!=items:
                    raise RuntimeError("Required resolution links missing")
        return {"schema_version":"0.1","tenant_id":tenant,"observation_id":observation,"connector_id":connector,
                "resolution_id":resolution,"binding_basis":"authorized_manual_mapping","bindings":chosen,
                "correlation_id":correlation},created
