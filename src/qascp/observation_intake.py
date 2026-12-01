"""Current registered connector authority and atomic observation T1 capture."""
from datetime import datetime,timezone
import hashlib
import json
import time
from uuid import uuid4
from .database import AccessDenied
from .identity import ConnectorCredential


class IntakeFault(Exception):
    def __init__(self,status,code):
        super().__init__(code)
        self.status,self.code=status,code


def stamp(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00","Z")


class Intake:
    def __init__(self,tenancy):
        self.tenancy=tenancy

    def accept(self,tenant,identity,value,raw,correlation,received_digest):
        pool=self.tenancy.pools.get(tenant)
        if pool is None or type(identity) is not ConnectorCredential:
            raise AccessDenied()
        if received_digest!=hashlib.sha256(raw).hexdigest():
            raise ValueError("Received entity digest mismatch")
        digest=received_digest
        failure,result=None,None
        with pool.connection(timeout=3) as conn:
            conn.operation_deadline=time.monotonic()+5
            with conn.transaction():
                conn.execute("SET LOCAL statement_timeout='2500ms'")
                conn.execute("SET LOCAL lock_timeout='1000ms'")
                conn.execute("SET LOCAL idle_in_transaction_session_timeout='3000ms'")
                conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(tenant,))
                member=conn.execute("SELECT actor_id::text,actor_type,active,authorization_version,permissions "
                                    "FROM qascp.lock_membership(%s,%s,%s)",
                                    (tenant,identity.issuer,identity.subject)).fetchone()
                if member is None:
                    raise AccessDenied()
                actor,kind,active,member_version,permissions=member
                event=str(uuid4())
                action,target_type,target="observation.deny","connector",value["connector_id"]
                version=str(member_version)
                registration=None
                if active and kind=="connector" and "observations:write" in permissions:
                    registration=conn.execute("SELECT active,authorization_version FROM "
                                               "qascp.lock_connector_registration(%s,%s,%s)",
                                               (tenant,actor,value["connector_id"])).fetchone()
                if not registration or not registration[0]:
                    failure=IntakeFault(403,"forbidden")
                else:
                    version+="."+str(registration[1])
                    try:
                        with conn.transaction():
                            now=conn.execute("SELECT clock_timestamp()").fetchone()[0]
                            if now.timestamp()>=identity.expires_at:
                                raise IntakeFault(401,"unauthorized")
                            result=self.persist(conn,tenant,actor,version,identity,value,raw,digest,event,correlation,now)
                            if conn.execute("SELECT clock_timestamp()").fetchone()[0].timestamp()>=identity.expires_at:
                                raise IntakeFault(401,"unauthorized")
                            action="observation.replay" if result["disposition"]=="duplicate" else "observation.accept"
                            target_type,target="observation",result["observation_id"]
                    except IntakeFault as exc:
                        failure=exc
                        action="observation.conflict" if exc.status==409 else "observation.deny"
                conn.execute("INSERT INTO qascp.intake_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,"
                             "authorization_version,action,resource_type,resource_id,outcome,correlation_id,payload_digest) "
                             "VALUES(%s,%s,'1.0',%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                             (tenant,event,actor,kind,version,action,target_type,target,
                              "denied" if failure else "succeeded",correlation,digest))
                if result is not None and conn.execute("SELECT clock_timestamp()").fetchone()[0].timestamp()>=identity.expires_at:
                    raise IntakeFault(401,"unauthorized")
        if failure:
            raise failure
        return result

    @staticmethod
    def persist(conn,tenant,actor,version,identity,value,raw,digest,event,correlation,now):
        connector=value["connector_id"]
        key=value["source_event_id"].encode("utf-8")
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",("qascp.observation:"+tenant+":"+connector,))
        if conn.execute("SELECT clock_timestamp()").fetchone()[0].timestamp()>=identity.expires_at:
            raise IntakeFault(401,"unauthorized")
        prior=conn.execute("SELECT observation_id::text,payload_digest,received_at,projection_state "
                           "FROM qascp.external_observation WHERE tenant_id=%s AND connector_id=%s AND source_event_key=%s",
                           (tenant,connector,key)).fetchone()
        if prior:
            observation,previous,received,state=prior
            if previous!=digest:
                raise IntakeFault(409,"conflict")
            return {"observation_id":observation,"tenant_id":tenant,"received_at":stamp(received),
                    "disposition":"duplicate","received_payload_digest":digest,"correlation_id":correlation,
                    "projection_state":state}
        count=conn.execute("SELECT count(*) FROM (SELECT 1 FROM qascp.external_observation "
                           "WHERE tenant_id=%s AND connector_id=%s LIMIT 100) bounded",(tenant,connector)).fetchone()[0]
        if count>=100:
            raise IntakeFault(429,"capacity_unavailable")
        observation=str(uuid4())
        context={"schema_version":"1.0","tenant_id":tenant,"principal_id":actor,"principal_type":"connector",
                 "authorization_version":version,"permissions":["observations:write"],"authenticated_at":stamp(now),
                 "expires_at":stamp(datetime.fromtimestamp(identity.expires_at,timezone.utc)),"correlation_id":correlation,
                 "established_by":"connector_authorization_service","connector_id":connector}
        normalized={"schema_version":"1.0","trusted_context":context,"connector_id":connector,
                    "source_event_id":value["source_event_id"],"observed_at":value["observed_at"],"received_at":stamp(now),
                    "event_type":value["event_type"],"received_payload_digest":digest,"digest_algorithm":"sha-256",
                    "digest_input":"received-http-entity-octets","normalizer_version":"connector-intake-0.1",
                    "resources":value["resources"],"original_evidence_status":"not_claimed"}
        if "corrects_source_event_id" in value:
            normalized["corrects_source_event_id"]=value["corrects_source_event_id"]
        if "original_evidence_claim" in value:
            claim=value["original_evidence_claim"]
            normalized.update(original_evidence_status="unavailable",original_evidence_reference=claim["authorized_reference"],
                              original_evidence_digest=claim["claimed_sha256"])
        conn.execute("INSERT INTO qascp.external_observation VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending',%s,%s)",
                     (tenant,observation,connector,actor,key,raw,digest,json.dumps(normalized,ensure_ascii=True,separators=(",",":")),
                      now,event,correlation))
        captured=conn.execute("SELECT event_id FROM qascp.observation_outbox WHERE tenant_id=%s AND observation_id=%s "
                              "AND payload_digest=%s AND correlation_id=%s",(tenant,observation,digest,correlation)).fetchone()
        if not captured:
            raise RuntimeError("Required observation capture missing")
        return {"observation_id":observation,"tenant_id":tenant,"received_at":stamp(now),"disposition":"accepted",
                "received_payload_digest":digest,"correlation_id":correlation,"projection_state":"pending"}
