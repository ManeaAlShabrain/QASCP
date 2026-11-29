"""Operator-only transactional migration; never invoked by application startup."""

import hashlib
from importlib.resources import files
import json
import os
from uuid import uuid4

import psycopg
from .config import tls_dsn


def migrate(dsn):
    if tls_dsn(dsn)["user"] != "qascp_migrator":
        raise ValueError("Dedicated migrator identity required")
    migrations = sorted(files("qascp").joinpath("migrations").iterdir(), key=lambda p: p.name)
    with psycopg.connect(dsn, autocommit=True, prepare_threshold=None) as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(51783021)")
            role = conn.execute("SELECT session_user").fetchone()[0]
            if role != "qascp_migrator":
                raise ValueError("Dedicated migrator identity required")
            conn.execute("CREATE TABLE IF NOT EXISTS public.qascp_migration_audit ("
                         "schema_version text NOT NULL CHECK(schema_version='0.1'), audit_event_id uuid PRIMARY KEY,"
                         "actor_id text NOT NULL, actor_type text NOT NULL CHECK(actor_type='workload'),"
                         "authorization_version text NOT NULL CHECK(authorization_version='migration-policy-0.1'),"
                         "action text NOT NULL CHECK(action='schema.migrate'), scope text NOT NULL CHECK(scope='noncustomer-migration'),"
                         "resource_type text NOT NULL CHECK(resource_type='schema'), resource_id text NOT NULL CHECK(resource_id='qascp'),"
                         "outcome text NOT NULL CHECK(outcome='succeeded'), occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),"
                         "correlation_id uuid NOT NULL, payload_digest text NOT NULL CHECK(payload_digest ~ '^[a-f0-9]{64}$'),"
                         "applied_versions jsonb NOT NULL CHECK(jsonb_typeof(applied_versions)='array'),"
                         "verified_versions jsonb NOT NULL CHECK(jsonb_typeof(verified_versions)='array'))")
            conn.execute("REVOKE ALL ON public.qascp_migration_audit FROM PUBLIC")
            conn.execute("CREATE TABLE IF NOT EXISTS public.qascp_migrations "
                         "(version text PRIMARY KEY, sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now(),"
                         "audit_event_id uuid NOT NULL REFERENCES public.qascp_migration_audit(audit_event_id) DEFERRABLE INITIALLY DEFERRED)")
            conn.execute("REVOKE ALL ON public.qascp_migrations FROM PUBLIC")
            applied = dict(conn.execute("SELECT version, sha256 FROM public.qascp_migrations").fetchall())
            expected = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in migrations}
            if set(applied) - set(expected) or any(expected[k] != v for k, v in applied.items()):
                raise ValueError("Migration history drift")
            event_id, correlation = str(uuid4()), str(uuid4())
            applied_versions = []
            for migration in migrations:
                if migration.name not in applied:
                    conn.execute(migration.read_text(encoding="utf-8"), prepare=False)
                    conn.execute("INSERT INTO public.qascp_migrations(version,sha256,audit_event_id) VALUES (%s,%s,%s)",
                                 (migration.name, expected[migration.name], event_id))
                    applied_versions.append(migration.name)
            digest = hashlib.sha256(json.dumps(expected, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            conn.execute("INSERT INTO public.qascp_migration_audit(schema_version,audit_event_id,actor_id,actor_type,"
                         "authorization_version,action,scope,resource_type,resource_id,outcome,correlation_id,"
                         "payload_digest,applied_versions,verified_versions) VALUES ('0.1',%s,'db:'||session_user,'workload',"
                         "'migration-policy-0.1','schema.migrate','noncustomer-migration','schema','qascp','succeeded',"
                         "%s,%s,%s::jsonb,%s::jsonb)", (event_id, correlation, digest, json.dumps(applied_versions), json.dumps(sorted(expected))))
    return {"audit_event_id": event_id, "correlation_id": correlation, "payload_digest": digest,
            "scope": "noncustomer-migration", "applied_versions": applied_versions, "verified_versions": sorted(expected)}


def main():
    try:
        receipt = migrate(os.environ["QASCP_MIGRATION_DSN"])
    except Exception:
        raise SystemExit("Migration failed; inspect through the restricted operator channel") from None
    print("QASCP_MIGRATION_RECEIPT="+json.dumps(receipt, sort_keys=True))
