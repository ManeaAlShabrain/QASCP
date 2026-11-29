"""Explicit DBA bootstrap/provisioning, outside the installed runtime artifact.

Credentials come from a private JSON file named by QASCP_OPERATOR_FILE.
No migration/provisioning operation is reachable through the HTTP application.
"""

import os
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
        else:
            raise ValueError("Choose bootstrap or provision")
    except Exception:
        raise SystemExit("Operator action failed; inspect through restricted operator channel") from None
    import json
    print("QASCP_OPERATOR_RECEIPT="+json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
