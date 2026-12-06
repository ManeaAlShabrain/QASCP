"""Explicit DBA bootstrap/provisioning, outside the installed runtime artifact.

Credentials come from a private JSON file named by QASCP_OPERATOR_FILE.
No migration/provisioning operation is reachable through the HTTP application.
"""

import os
import hashlib
import json
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql

from qascp.config import https_origin, strict_json, tls_dsn, uuid_text


def append_bootstrap_event(conn, event_id, correlation):
    return conn.execute("INSERT INTO public.qascp_bootstrap_audit "
                        "(schema_version,event_id,actor_id,actor_type,authorization_version,action,scope,"
                        "resource_type,resource_id,outcome,correlation_id) "
                        "VALUES ('0.1',%s,'db:'||session_user,'workload','operator-policy-0.1','platform.bootstrap',"
                        "'noncustomer-bootstrap','database',current_database(),'succeeded',%s) "
                        "RETURNING event_id::text,correlation_id::text", (event_id, correlation)).fetchone()


def bootstrap(admin_dsn, migrator_password):
    tls_dsn(admin_dsn)
    if not isinstance(migrator_password, str) or not 32 <= len(migrator_password) <= 256:
        raise ValueError("Strong operator-generated credential required")
    with psycopg.connect(admin_dsn) as conn:
        database = conn.execute("SELECT current_database()").fetchone()[0]
        for role in ("qascp_owner", "qascp_metadata"):
            conn.execute(sql.SQL("CREATE ROLE {} NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION").format(sql.Identifier(role)))
        conn.execute(sql.SQL("CREATE ROLE qascp_migrator LOGIN INHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD {}").format(sql.Literal(migrator_password)))
        conn.execute("GRANT qascp_owner, qascp_metadata TO qascp_migrator")
        conn.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(database)))
        conn.execute(sql.SQL("GRANT CONNECT, CREATE ON DATABASE {} TO qascp_migrator").format(sql.Identifier(database)))
        conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        conn.execute("GRANT USAGE, CREATE ON SCHEMA public TO qascp_migrator")
        conn.execute("CREATE TABLE public.qascp_bootstrap_audit (schema_version text NOT NULL CHECK(schema_version='0.1'),"
                     "event_id uuid PRIMARY KEY, actor_id text NOT NULL, actor_type text NOT NULL CHECK(actor_type='workload'),"
                     "authorization_version text NOT NULL, action text NOT NULL CHECK(action='platform.bootstrap'),"
                     "scope text NOT NULL CHECK(scope='noncustomer-bootstrap'), resource_type text NOT NULL CHECK(resource_type='database'),"
                     "resource_id text NOT NULL, outcome text NOT NULL CHECK(outcome='succeeded'),"
                     "occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(), correlation_id uuid NOT NULL)")
        conn.execute("ALTER TABLE public.qascp_bootstrap_audit OWNER TO qascp_metadata")
        conn.execute("REVOKE ALL ON public.qascp_bootstrap_audit FROM PUBLIC")
        receipt = append_bootstrap_event(conn, str(uuid4()), str(uuid4()))
    return {"event_id": receipt[0], "correlation_id": receipt[1], "scope": "noncustomer-bootstrap"}


def provision(admin_dsn, tenant, password, display_name, issuer, subject, actor):
    tls_dsn(admin_dsn)
    https_origin(issuer)
    if (not isinstance(password, str) or not 32 <= len(password) <= 256
            or not isinstance(subject, str) or not 1 <= len(subject) <= 256
            or not isinstance(display_name, str) or not 1 <= len(display_name) <= 200):
        raise ValueError("Invalid provisioning input")
    uuid_text(tenant)
    uuid_text(actor)
    role = "qascp_t_" + tenant.replace("-", "")
    with psycopg.connect(admin_dsn) as conn:
        database = conn.execute("SELECT current_database()").fetchone()[0]
        conn.execute(sql.SQL("CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD {}").format(sql.Identifier(role), sql.Literal(password)))
        conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(database), sql.Identifier(role)))
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA qascp, qascp_meta TO {}").format(sql.Identifier(role)))
        conn.execute(sql.SQL("GRANT EXECUTE ON FUNCTION qascp_meta.bound_tenant() TO {}").format(sql.Identifier(role)))
        conn.execute(sql.SQL("GRANT EXECUTE ON FUNCTION qascp.lock_membership(uuid,text,text) TO {}").format(sql.Identifier(role)))
        conn.execute(sql.SQL("GRANT SELECT ON qascp.tenant_profile, qascp.membership TO {}").format(sql.Identifier(role)))
        conn.execute(sql.SQL("GRANT INSERT ON qascp.access_audit TO {}").format(sql.Identifier(role)))
        # Schema001 remains a supported pre-upgrade state. No inventory
        # capability exists until002 is installed; no automatic user promotion.
        if conn.execute("SELECT to_regclass('qascp.inventory_source')").fetchone()[0] is not None:
            conn.execute(sql.SQL("GRANT SELECT,INSERT,UPDATE ON qascp.inventory_source,qascp.inventory_acl,qascp.resource_registry,qascp.asset_record,qascp.identity_record,qascp.source_binding TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT INSERT ON qascp.inventory_audit TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT EXECUTE ON FUNCTION qascp.lock_inventory_member(uuid,uuid) TO {}").format(sql.Identifier(role)))
        if conn.execute("SELECT to_regclass('qascp.graph_snapshot')").fetchone()[0] is not None:
            conn.execute(sql.SQL("GRANT SELECT,INSERT,DELETE ON qascp.graph_snapshot TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT INSERT ON qascp.graph_snapshot_audit TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT EXECUTE ON FUNCTION qascp.lock_graph_member(uuid,uuid) TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT EXECUTE ON FUNCTION qascp.lock_graph_snapshot(uuid,uuid,uuid,text) TO {}").format(sql.Identifier(role)))
        if conn.execute("SELECT to_regclass('qascp.graph_manual_observation')").fetchone()[0] is not None:
            conn.execute(sql.SQL("GRANT SELECT,INSERT ON qascp.graph_manual_observation,qascp.graph_claim TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT SELECT,INSERT,UPDATE ON qascp.graph_state TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT INSERT ON qascp.graph_audit TO {}").format(sql.Identifier(role)))
        if conn.execute("SELECT to_regclass('qascp.outbox_event')").fetchone()[0] is not None:
            conn.execute(sql.SQL("GRANT SELECT,INSERT ON qascp.outbox_event TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT SELECT ON qascp.outbox_document TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT INSERT ON qascp.outbox_audit TO {}").format(sql.Identifier(role)))
        if conn.execute("SELECT to_regclass('qascp.connector_registration')").fetchone()[0] is not None:
            conn.execute(sql.SQL("GRANT SELECT ON qascp.connector_registration,qascp.observation_outbox_document TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT SELECT,INSERT ON qascp.external_observation,qascp.observation_outbox TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT INSERT ON qascp.intake_audit TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT EXECUTE ON FUNCTION qascp.lock_connector_registration(uuid,uuid,uuid) TO {}").format(sql.Identifier(role)))
        if conn.execute("SELECT to_regclass('qascp.connector_resolution_scope')").fetchone()[0] is not None:
            conn.execute(sql.SQL("GRANT SELECT,INSERT ON qascp.canonical_source_map,qascp.observation_resolution,qascp.observation_resolution_link TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT INSERT ON qascp.resolution_audit TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT EXECUTE ON FUNCTION qascp.lock_resolution_observation(uuid,uuid,uuid) TO {}").format(sql.Identifier(role)))
        if conn.execute("SELECT to_regclass('qascp.event_record')").fetchone()[0] is not None:
            conn.execute(sql.SQL("GRANT SELECT,INSERT ON qascp.event_record,qascp.event_outbox TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT SELECT ON qascp.event_outbox_document TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT INSERT ON qascp.event_audit TO {}").format(sql.Identifier(role)))
        if conn.execute("SELECT to_regclass('qascp.event_projection')").fetchone()[0] is not None:
            conn.execute(sql.SQL("GRANT SELECT,INSERT ON qascp.projection_receipt,qascp.event_projection,qascp.event_projection_edge TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT SELECT ON qascp.projection_receipt_document TO {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("GRANT EXECUTE ON FUNCTION qascp.lock_projection_event(uuid,uuid),qascp.lock_event_graph_scopes(uuid,uuid) TO {}").format(sql.Identifier(role)))
        conn.execute("INSERT INTO qascp_meta.role_tenant VALUES (%s,%s)", (role, tenant))
        conn.execute("INSERT INTO qascp.tenant_profile VALUES (%s,%s)", (tenant, display_name))
        conn.execute("INSERT INTO qascp.membership VALUES (%s,%s,%s,%s,'user',true,1,ARRAY['tenancy:read'])",
                     (tenant, actor, issuer, subject))
        event, correlation = str(uuid4()), str(uuid4())
        receipt = conn.execute("INSERT INTO qascp.operator_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,"
                               "authorization_version,action,resource_type,resource_id,outcome,correlation_id) "
                               "VALUES (%s,%s,'1.0','db:'||session_user,'workload','operator-policy-0.1',"
                               "'tenant.provision','tenant',%s,'succeeded',%s) RETURNING audit_event_id::text,correlation_id::text",
                               (tenant, event, tenant, correlation)).fetchone()
    return {"event_id": receipt[0], "correlation_id": receipt[1], "tenant_id": tenant}


def authorize_inventory(admin_dsn, tenant, actor):
    tls_dsn(admin_dsn)
    uuid_text(tenant)
    uuid_text(actor)
    with psycopg.connect(admin_dsn) as conn:
        row = conn.execute("SELECT permissions,authorization_version,active,actor_type FROM qascp.membership "
                           "WHERE tenant_id=%s AND actor_id=%s FOR UPDATE", (tenant, actor)).fetchone()
        if not row or not row[2] or row[3] != "user":
            raise ValueError("Active human membership required")
        permissions = sorted(set(row[0]) | {"inventory:read", "inventory:write", "inventory:admin"})
        next_version = row[1]+int(permissions != sorted(row[0]))
        conn.execute("UPDATE qascp.membership SET permissions=%s,authorization_version=%s WHERE tenant_id=%s AND actor_id=%s",
                     (permissions, next_version, tenant, actor))
        event, correlation = str(uuid4()), str(uuid4())
        digest = hashlib.sha256(json.dumps({"actor_id": actor, "permissions": permissions}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        conn.execute("INSERT INTO qascp.inventory_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,authorization_version,"
                     "action,resource_type,resource_id,outcome,correlation_id,input_version,payload_digest) "
                     "VALUES (%s,%s,'1.0','db:'||session_user,'workload','inventory-operator-policy-0.1','inventory.authorize','membership',"
                     "%s,'succeeded',%s,%s,%s)", (tenant, event, actor, correlation, str(next_version), digest))
    return {"event_id": event, "correlation_id": correlation, "tenant_id": tenant, "actor_id": actor, "authorization_version": next_version}


def authorize_graph(admin_dsn,tenant,actor,write=False):
    tls_dsn(admin_dsn)
    uuid_text(tenant)
    uuid_text(actor)
    if type(write) is not bool:
        raise ValueError("Explicit Boolean graph write flag required")
    with psycopg.connect(admin_dsn) as conn:
        row=conn.execute("SELECT permissions,authorization_version,active,actor_type FROM qascp.membership "
                         "WHERE tenant_id=%s AND actor_id=%s FOR UPDATE",(tenant,actor)).fetchone()
        if not row or not row[2] or row[3]!="user":
            raise ValueError("Active human membership required")
        permissions=sorted(set(row[0])|{"graph:read"}|({"graph:write"} if write else set()))
        version=row[1]+int(permissions!=sorted(row[0]))
        conn.execute("UPDATE qascp.membership SET permissions=%s,authorization_version=%s WHERE tenant_id=%s AND actor_id=%s",
                     (permissions,version,tenant,actor))
        event,correlation=str(uuid4()),str(uuid4())
        digest=hashlib.sha256(json.dumps({"actor_id":actor,"permissions":permissions},sort_keys=True,separators=(",",":")).encode()).hexdigest()
        conn.execute("INSERT INTO qascp.graph_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,"
                     "authorization_version,action,resource_type,resource_id,outcome,correlation_id,payload_digest) "
                     "VALUES (%s,%s,'1.0','db:'||session_user,'workload','graph-operator-policy-0.1','graph.authorize',"
                     "'membership',%s,'succeeded',%s,%s)",(tenant,event,actor,correlation,digest))
    return {"event_id":event,"correlation_id":correlation,"tenant_id":tenant,"actor_id":actor,"authorization_version":version}


def register_connector(admin_dsn,tenant,connector,actor,issuer,subject,active,expected_version):
    tls_dsn(admin_dsn)
    for identifier in (tenant,connector,actor):
        uuid_text(identifier)
    https_origin(issuer)
    if (type(active) is not bool or type(expected_version) is not int or not 0<=expected_version<2147483647
            or type(subject) is not str or not 1<=len(subject)<=256 or any(ord(c)<32 for c in subject)):
        raise ValueError("Invalid connector registration")
    subject.encode("utf-8",errors="strict")
    with psycopg.connect(admin_dsn) as conn:
        member=conn.execute("SELECT issuer,subject,actor_type,active,permissions,authorization_version FROM qascp.membership "
                            "WHERE tenant_id=%s AND actor_id=%s FOR UPDATE",(tenant,actor)).fetchone()
        if member is None:
            if expected_version!=0:
                raise ValueError("Missing registered principal")
            conn.execute("INSERT INTO qascp.membership VALUES(%s,%s,%s,%s,'connector',true,1,ARRAY['observations:write'])",
                         (tenant,actor,issuer,subject))
        elif member[:3]!=(issuer,subject,"connector") or not member[3] or "observations:write" not in member[4]:
            raise ValueError("Existing connector authority does not match")
        current=conn.execute("SELECT actor_id::text,authorization_version FROM qascp.connector_registration "
                             "WHERE tenant_id=%s AND connector_id=%s FOR UPDATE",(tenant,connector)).fetchone()
        if current is None:
            if expected_version!=0:
                raise ValueError("Stale registration version")
            version=1
            conn.execute("INSERT INTO qascp.connector_registration VALUES(%s,%s,%s,%s,%s)",(tenant,connector,actor,active,version))
        else:
            if current!=(actor,expected_version):
                raise ValueError("Stale or reassigned registration")
            version=expected_version+1
            conn.execute("UPDATE qascp.connector_registration SET active=%s,authorization_version=%s "
                         "WHERE tenant_id=%s AND connector_id=%s",(active,version,tenant,connector))
        event,correlation=str(uuid4()),str(uuid4())
        digest=hashlib.sha256(json.dumps({"connector_id":connector,"actor_id":actor,"active":active,"version":version},
                                         sort_keys=True,separators=(",",":")).encode()).hexdigest()
        conn.execute("INSERT INTO qascp.intake_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,"
                     "authorization_version,action,resource_type,resource_id,outcome,correlation_id,payload_digest) "
                     "VALUES(%s,%s,'1.0','db:'||session_user,'workload','connector-operator-policy-0.1','connector.register',"
                     "'connector',%s,'succeeded',%s,%s)",(tenant,event,connector,correlation,digest))
    return {"event_id":event,"correlation_id":correlation,"tenant_id":tenant,"connector_id":connector,"authorization_version":version}


def authorize_resolution(admin_dsn,tenant,connector,actor,source,active,expected_version):
    tls_dsn(admin_dsn)
    for identifier in (tenant,connector,actor,source):
        uuid_text(identifier)
    if type(active) is not bool or type(expected_version) is not int or not 0<=expected_version<2147483647:
        raise ValueError("Explicit version and active flag required")
    with psycopg.connect(admin_dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        conn.execute("SET LOCAL statement_timeout='2500ms'")
        conn.execute("SET LOCAL lock_timeout='1000ms'")
        human=conn.execute("SELECT actor_type,active,permissions FROM qascp.membership WHERE tenant_id=%s AND actor_id=%s FOR SHARE",
                           (tenant,actor)).fetchone()
        if not human or human[0]!="user" or (active and (not human[1] or "inventory:write" not in human[2])):
            raise ValueError("Authorized human membership required")
        registered=conn.execute("SELECT actor_id::text FROM qascp.connector_registration WHERE tenant_id=%s AND connector_id=%s",
                                (tenant,connector)).fetchone()
        if not registered:
            raise ValueError("Registered connector required")
        member=conn.execute("SELECT active,actor_type,permissions FROM qascp.membership WHERE tenant_id=%s AND actor_id=%s FOR SHARE",
                            (tenant,registered[0])).fetchone()
        registration=conn.execute("SELECT active FROM qascp.connector_registration WHERE tenant_id=%s AND connector_id=%s AND actor_id=%s FOR SHARE",
                                  (tenant,connector,registered[0])).fetchone()
        if active and (not member or not member[0] or member[1]!="connector" or "observations:write" not in member[2]
                       or not registration or not registration[0]):
            raise ValueError("Active connector required")
        inventory=conn.execute("SELECT active FROM qascp.inventory_source WHERE tenant_id=%s AND source_id=%s FOR SHARE",(tenant,source)).fetchone()
        access=conn.execute("SELECT active,permissions FROM qascp.inventory_acl WHERE tenant_id=%s AND source_id=%s AND actor_id=%s FOR SHARE",
                            (tenant,source,actor)).fetchone()
        if not inventory or (active and (not inventory[0] or not access or not access[0]
                                         or not {"read","write"}<=set(access[1]))):
            raise ValueError("Current canonical source authority required")
        # Match the data-plane order: ACL row before namespace serialization.
        # An absent row is rechecked after serialization for first-grant races.
        conn.execute("SELECT version FROM qascp.connector_resolution_acl WHERE tenant_id=%s AND connector_id=%s AND actor_id=%s FOR UPDATE",
                     (tenant,connector,actor)).fetchone()
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",("qascp.resolution:"+tenant+":"+connector,))
        scope=conn.execute("SELECT canonical_source_id::text FROM qascp.connector_resolution_scope WHERE tenant_id=%s AND connector_id=%s FOR SHARE",
                           (tenant,connector)).fetchone()
        if scope is None:
            if not active or expected_version!=0:
                raise ValueError("Missing namespace source scope")
            conn.execute("INSERT INTO qascp.connector_resolution_scope VALUES(%s,%s,%s)",(tenant,connector,source))
        elif scope[0]!=source:
            raise ValueError("Canonical source reassignment prohibited")
        prior=conn.execute("SELECT version FROM qascp.connector_resolution_acl WHERE tenant_id=%s AND connector_id=%s AND actor_id=%s FOR UPDATE",
                           (tenant,connector,actor)).fetchone()
        if (prior is None and expected_version!=0) or (prior is not None and prior[0]!=expected_version):
            raise ValueError("Stale namespace grant")
        version=expected_version+1
        if prior is None:
            conn.execute("INSERT INTO qascp.connector_resolution_acl VALUES(%s,%s,%s,%s,%s)",(tenant,connector,actor,active,version))
        else:
            conn.execute("UPDATE qascp.connector_resolution_acl SET active=%s,version=%s WHERE tenant_id=%s AND connector_id=%s AND actor_id=%s",
                         (active,version,tenant,connector,actor))
        event,correlation=str(uuid4()),str(uuid4())
        digest=hashlib.sha256(json.dumps({"connector":connector,"actor":actor,"source":source,"active":active,"version":version},
                                         sort_keys=True,separators=(",",":")).encode()).hexdigest()
        conn.execute("INSERT INTO qascp.resolution_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,authorization_version,"
                     "action,resource_type,resource_id,outcome,correlation_id,payload_digest) VALUES(%s,%s,'1.0','db:'||session_user,"
                     "'workload','resolution-operator-policy-0.1','resolution.authorize','connector',%s,'succeeded',%s,%s)",
                     (tenant,event,connector,correlation,digest))
    return {"tenant_id":tenant,"connector_id":connector,"actor_id":actor,"version":version,"event_id":event,"correlation_id":correlation}


def authorize_projection(admin_dsn,tenant,connector,active,expected_version):
    tls_dsn(admin_dsn)
    uuid_text(tenant);uuid_text(connector)
    if type(active) is not bool or type(expected_version) is not int or not 0<=expected_version<2147483647:
        raise ValueError("Explicit version and active flag required")
    with psycopg.connect(admin_dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        conn.execute("SET LOCAL statement_timeout='2500ms'")
        conn.execute("SET LOCAL lock_timeout='1000ms'")
        role="qascp_t_"+tenant.replace("-","")
        if conn.execute("SELECT login_name FROM qascp_meta.role_tenant WHERE tenant_id=%s AND login_name=%s",(tenant,role)).fetchone() is None:
            raise ValueError("Authenticated tenant workload binding required")
        scope=conn.execute("SELECT r.actor_id::text,s.canonical_source_id::text FROM qascp.connector_registration r "
                           "JOIN qascp.connector_resolution_scope s USING(tenant_id,connector_id) WHERE r.tenant_id=%s AND r.connector_id=%s",
                           (tenant,connector)).fetchone()
        if scope is None:
            raise ValueError("Existing canonical namespace required")
        member=conn.execute("SELECT active,actor_type,permissions FROM qascp.membership WHERE tenant_id=%s AND actor_id=%s FOR SHARE",
                            (tenant,scope[0])).fetchone()
        reg=conn.execute("SELECT active FROM qascp.connector_registration WHERE tenant_id=%s AND connector_id=%s FOR SHARE",(tenant,connector)).fetchone()
        source=conn.execute("SELECT active FROM qascp.inventory_source WHERE tenant_id=%s AND source_id=%s FOR SHARE",(tenant,scope[1])).fetchone()
        conn.execute("SELECT canonical_source_id FROM qascp.connector_resolution_scope WHERE tenant_id=%s AND connector_id=%s FOR SHARE",(tenant,connector))
        if active and (not member or not member[0] or member[1]!="connector" or "observations:write" not in member[2]
                       or not reg or not reg[0] or not source or not source[0]):
            raise ValueError("Current connector/source authority required")
        prior=conn.execute("SELECT version FROM qascp.projector_grant WHERE tenant_id=%s AND connector_id=%s FOR UPDATE",(tenant,connector)).fetchone()
        if (prior[0] if prior else 0)!=expected_version:
            raise ValueError("Stale projection grant")
        version=expected_version+1
        if prior:
            conn.execute("UPDATE qascp.projector_grant SET active=%s,version=%s WHERE tenant_id=%s AND connector_id=%s",(active,version,tenant,connector))
        else:
            conn.execute("INSERT INTO qascp.projector_grant VALUES(%s,%s,%s,%s,%s,%s)",(tenant,connector,scope[1],role,active,version))
        audit,correlation=str(uuid4()),str(uuid4())
        digest=hashlib.sha256(json.dumps({"tenant":tenant,"connector":connector,"principal":role,"active":active,"version":version},
                                         sort_keys=True,separators=(",",":")).encode()).hexdigest()
        conn.execute("INSERT INTO qascp.graph_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,authorization_version,"
                     "action,resource_type,resource_id,outcome,correlation_id,payload_digest) VALUES(%s,%s,'1.0','db:'||session_user,'workload',"
                     "'projection-operator-policy-0.1','graph.projection.authorize','graph_source',%s,'succeeded',%s,%s)",
                     (tenant,audit,connector,correlation,digest))
    return {"tenant_id":tenant,"connector_id":connector,"version":version,"event_id":audit,"correlation_id":correlation}


def main():
    import sys
    try:
        path = Path(os.environ["QASCP_OPERATOR_FILE"])
        if path.stat().st_size > 65536 or path.is_symlink() or (os.name == "posix" and path.stat().st_mode & 0o077):
            raise ValueError("Invalid operator file")
        value = strict_json(path.read_bytes())
        if sys.argv[1:] == ["bootstrap"]:
            receipt = bootstrap(value["admin_dsn"], value["migrator_password"])
        elif sys.argv[1:] == ["provision"]:
            receipt = provision(value["admin_dsn"], **value["tenant"])
        elif sys.argv[1:] == ["inventory-authorize"]:
            receipt = authorize_inventory(value["admin_dsn"], **value["inventory_authorization"])
        elif sys.argv[1:] == ["graph-authorize"]:
            receipt = authorize_graph(value["admin_dsn"], **value["graph_authorization"])
        elif sys.argv[1:] == ["connector-register"]:
            receipt = register_connector(value["admin_dsn"], **value["connector_registration"])
        elif sys.argv[1:] == ["resolution-authorize"]:
            receipt = authorize_resolution(value["admin_dsn"], **value["resolution_authorization"])
        elif sys.argv[1:] == ["projection-authorize"]:
            receipt = authorize_projection(value["admin_dsn"], **value["projection_authorization"])
        else:
            raise ValueError("Unknown operator action")
    except Exception:
        raise SystemExit("Operator action failed; inspect through restricted operator channel") from None
    import json
    print("QASCP_OPERATOR_RECEIPT="+json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
