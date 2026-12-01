"""Installed PostgreSQL snapshot storage tests; no graph HTTP/provenance claim."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from importlib.resources import files
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import jsonschema
import psycopg
from psycopg import sql

from qascp.graph_core import GraphError, Node, Scope, Snapshot
from qascp.graph_snapshot_db import PostgresSnapshots
from qascp.graph_snapshot_codec import encode
from qascp.migrate import migrate
from support import ACTOR, Lab, ROOT, TENANTS


class DurableGraphSnapshots(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lab = Lab.__new__(Lab)
        cls.addClassCleanup(cls.lab.close)
        cls.lab.__init__()
        # Explicit synthetic fixture grant, outside application/operator runtime.
        with psycopg.connect(cls.lab.admin) as conn:
            conn.execute("UPDATE qascp.membership SET permissions=permissions||ARRAY['graph:read']")
            cls.second_actor = str(uuid4())
            for tenant in TENANTS:
                conn.execute("INSERT INTO qascp.membership VALUES(%s,%s,%s,'snapshot-second-principal','user',true,1,ARRAY['graph:read'])",
                             (tenant,cls.second_actor,cls.lab.issuer.url))

    def setUp(self):
        with psycopg.connect(self.lab.admin) as conn:
            conn.execute("DELETE FROM qascp.graph_snapshot")
        self.repository = PostgresSnapshots()
        self.scope = Scope(TENANTS[0],ACTOR,"synthetic-current-policy1")

    def snapshot(self, scope=None, **changes):
        now = datetime.now(timezone.utc)
        value = Snapshot(scope or self.scope,str(uuid4()),str(uuid4()),"synthetic-commit-position",now,now,
                         now+timedelta(seconds=300),(Node(str(uuid4()),"asset"),),())
        return replace(value,**changes)

    def save(self, snapshot):
        correlation = str(uuid4())
        with psycopg.connect(self.lab.connections[snapshot.scope.tenant_id]) as conn:
            with conn.transaction():
                self.repository.save(conn,snapshot,snapshot.scope,correlation)
        return correlation

    def load(self, snapshot_id, scope=None):
        scope = scope or self.scope
        correlation = str(uuid4())
        with psycopg.connect(self.lab.connections[scope.tenant_id]) as conn:
            with conn.transaction():
                result = self.repository.load(conn,snapshot_id,scope,correlation)
        return result,correlation

    def admin(self, query, params=()):
        with psycopg.connect(self.lab.admin) as conn:
            result = conn.execute(query,params)
            return result.fetchall() if result.description else []

    def test_01_persisted_roundtrip_recreated_repository_and_attributable_audit(self):
        snapshot = self.snapshot()
        correlation = self.save(snapshot)
        self.repository = PostgresSnapshots()
        self.assertEqual(self.load(snapshot.snapshot_id)[0],snapshot)
        event = self.admin("SELECT to_jsonb(a) FROM qascp.graph_snapshot_audit a WHERE correlation_id=%s",(correlation,))[0][0]
        schema = json.loads((ROOT/"contracts/qascp-2/audit-event.schema.json").read_text())
        jsonschema.Draft202012Validator(schema,format_checker=jsonschema.FormatChecker()).validate(event)
        self.assertEqual((event["actor_type"],event["actor_id"]),("workload","db:qascp_t_"+TENANTS[0].replace("-","")))
        self.assertEqual(event["action"],"graph.snapshot.create")
        self.assertTrue(files("qascp").joinpath("migrations/003_graph_snapshots.sql").is_file())
        import qascp.graph_snapshot_db as module
        self.assertFalse(Path(module.__file__).resolve().is_relative_to(ROOT/"src"))

    def test_02_tenant_principal_policy_and_absence_have_no_payload_and_denied_audit(self):
        snapshot = self.snapshot()
        self.save(snapshot)
        for scope, target in ((replace(self.scope,tenant_id=TENANTS[1]),snapshot.snapshot_id),
                              (replace(self.scope,principal_id=str(uuid4())),snapshot.snapshot_id),
                              (replace(self.scope,authorization_version="changed-policy"),snapshot.snapshot_id),
                              (self.scope,str(uuid4()))):
            result,correlation = self.load(target,scope)
            self.assertIsNone(result)
            self.assertEqual(self.admin("SELECT outcome FROM qascp.graph_snapshot_audit WHERE correlation_id=%s",(correlation,)),[("denied",)])
        with psycopg.connect(self.lab.connections[TENANTS[0]]) as conn:
            with conn.transaction():
                with self.assertRaises(GraphError):
                    self.repository.load(conn,snapshot.snapshot_id,replace(self.scope,tenant_id=TENANTS[1]),str(uuid4()))

    def test_03_concurrent_process_independent_connections_enforce_tenant_quota(self):
        def admit(index):
            try:
                scope = replace(self.scope,principal_id=self.second_actor) if index%2 else self.scope
                self.save(self.snapshot(scope))
                return True
            except psycopg.errors.ProgramLimitExceeded:
                return False
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(admit,range(24)))
        self.assertEqual(sum(results),20)
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.graph_snapshot WHERE tenant_id=%s",(TENANTS[0],)),[(20,)])
        self.save(self.snapshot(replace(self.scope,tenant_id=TENANTS[1])))

    def test_04_snapshot_mutation_and_read_audit_failures_are_closed(self):
        snapshot = self.snapshot()
        self.admin("ALTER TABLE qascp.graph_snapshot_audit ADD CONSTRAINT snapshot_audit_unavailable CHECK(false) NOT VALID")
        try:
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.save(snapshot)
            self.assertEqual(self.admin("SELECT count(*) FROM qascp.graph_snapshot"),[(0,)])
        finally:
            self.admin("ALTER TABLE qascp.graph_snapshot_audit DROP CONSTRAINT snapshot_audit_unavailable")
        self.save(snapshot)
        self.admin("ALTER TABLE qascp.graph_snapshot_audit ADD CONSTRAINT snapshot_audit_unavailable CHECK(false) NOT VALID")
        try:
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.load(snapshot.snapshot_id)
            with psycopg.connect(self.lab.connections[TENANTS[0]]) as conn:
                with self.assertRaises(psycopg.errors.CheckViolation):
                    with conn.transaction():
                        self.repository.discard(conn,snapshot.snapshot_id,self.scope,str(uuid4()))
            self.assertEqual(self.admin("SELECT count(*) FROM qascp.graph_snapshot"),[(1,)])
        finally:
            self.admin("ALTER TABLE qascp.graph_snapshot_audit DROP CONSTRAINT snapshot_audit_unavailable")

    def test_05_membership_changes_atomically_invalidate_without_automatic_permission_grants(self):
        snapshot = self.snapshot()
        self.save(snapshot)
        self.admin("UPDATE qascp.membership SET active=false,authorization_version=authorization_version+1 WHERE tenant_id=%s AND actor_id=%s",(TENANTS[0],ACTOR))
        try:
            self.assertIsNone(self.load(snapshot.snapshot_id)[0])
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                self.save(self.snapshot())
        finally:
            self.admin("UPDATE qascp.membership SET active=true,authorization_version=authorization_version+1 WHERE tenant_id=%s AND actor_id=%s",(TENANTS[0],ACTOR))
        self.assertIsNone(self.load(snapshot.snapshot_id)[0])

    def test_06_inventory_changes_invalidate_only_their_tenant_and_roll_back_on_audit_failure(self):
        snapshots = [self.snapshot(),self.snapshot(replace(self.scope,tenant_id=TENANTS[1]))]
        for snapshot in snapshots:
            self.save(snapshot)
        source = str(uuid4())
        with psycopg.connect(self.lab.admin) as conn:
            conn.execute("INSERT INTO qascp.inventory_source VALUES (%s,%s,'manual',%s,'Synthetic snapshot source',true,1)",(TENANTS[0],source,ACTOR))
        self.assertIsNone(self.load(snapshots[0].snapshot_id)[0])
        self.assertEqual(self.load(snapshots[1].snapshot_id,snapshots[1].scope)[0],snapshots[1])
        self.save(snapshots[0])
        self.admin("ALTER TABLE qascp.graph_snapshot_audit ADD CONSTRAINT snapshot_delete_unavailable CHECK(action<>'graph.snapshot.delete') NOT VALID")
        try:
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.admin("UPDATE qascp.inventory_source SET active=false,version=version+1 WHERE tenant_id=%s AND source_id=%s",(TENANTS[0],source))
            self.assertEqual(self.admin("SELECT active,version FROM qascp.inventory_source WHERE tenant_id=%s AND source_id=%s",(TENANTS[0],source)),[(True,1)])
            self.assertEqual(self.load(snapshots[0].snapshot_id)[0],snapshots[0])
        finally:
            self.admin("ALTER TABLE qascp.graph_snapshot_audit DROP CONSTRAINT snapshot_delete_unavailable")

    def test_07_immutable_rows_append_only_audit_and_forged_tenant_guc_are_denied(self):
        snapshot = self.snapshot()
        self.save(snapshot)
        for statement in ("UPDATE qascp.graph_snapshot SET authorization_version='forged'",
                          "SELECT * FROM qascp.graph_snapshot_audit",
                          "DELETE FROM qascp.graph_snapshot_audit",
                          "TRUNCATE qascp.graph_snapshot_audit"):
            with psycopg.connect(self.lab.connections[TENANTS[0]]) as conn:
                conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[0],))
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement)
                conn.rollback()
        with psycopg.connect(self.lab.connections[TENANTS[0]]) as conn:
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[1],))
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.graph_snapshot").fetchone()[0],0)
        other = self.snapshot(replace(self.scope,tenant_id=TENANTS[1]))
        with psycopg.connect(self.lab.connections[TENANTS[0]]) as conn:
            conn.execute("SELECT set_config('qascp.tenant_id',%s,true)",(TENANTS[1],))
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                conn.execute("INSERT INTO qascp.graph_snapshot VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb)",
                             (TENANTS[1],other.snapshot_id,ACTOR,other.scope.authorization_version,
                              other.knowledge_cutoff,other.expires_at,encode(other)))
            conn.rollback()

    def test_08_real_expiry_prunes_rows_on_admission_and_duplicate_ids_cannot_replace(self):
        now = datetime.now(timezone.utc)
        old = self.snapshot(knowledge_cutoff=now-timedelta(seconds=298),valid_at=now-timedelta(seconds=298),
                            expires_at=now+timedelta(seconds=2))
        self.save(old)
        with self.assertRaises(psycopg.errors.UniqueViolation):
            self.save(old)
        with psycopg.connect(self.lab.admin) as conn:
            conn.execute("SELECT pg_sleep(2.1)")
        self.assertIsNone(self.load(old.snapshot_id)[0])
        self.save(self.snapshot())
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.graph_snapshot WHERE tenant_id=%s",(TENANTS[0],)),[(1,)])
        self.assertEqual(self.admin("SELECT count(*) FROM qascp.graph_snapshot_audit WHERE resource_id=%s AND action='graph.snapshot.delete'",(old.snapshot_id,)),[(1,)])

    def test_09_schema002_upgrade_preserves_history_membership_and_prior_https(self):
        lab = Lab.__new__(Lab)
        self.addCleanup(lab.close)
        lab.__init__(baseline_only=True)
        class Resources:
            def __init__(self, folder):
                self.folder = folder

            def joinpath(self, name):
                return self.folder
        with tempfile.TemporaryDirectory() as folder:
            for name in ("001_tenancy.sql","002_inventory.sql"):
                (Path(folder)/name).write_bytes(files("qascp").joinpath("migrations/"+name).read_bytes())
            with patch("qascp.migrate.files",return_value=Resources(Path(folder))):
                migrate(lab.migrator)
        self.assertEqual(lab.request().status_code,200)
        with psycopg.connect(lab.admin) as conn:
            before = conn.execute("SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version").fetchall()
            members = conn.execute("SELECT tenant_id,actor_id,permissions,authorization_version FROM qascp.membership ORDER BY tenant_id").fetchall()
        receipt = migrate(lab.migrator)
        expected=sorted(p.name for p in files("qascp").joinpath("migrations").iterdir() if p.name not in {r[0] for r in before})
        self.assertEqual(receipt["applied_versions"],expected)
        with psycopg.connect(lab.admin) as conn:
            after = conn.execute("SELECT version,sha256,audit_event_id FROM public.qascp_migrations ORDER BY version").fetchall()
            self.assertEqual(after[:2],before)
            self.assertEqual(conn.execute("SELECT tenant_id,actor_id,permissions,authorization_version FROM qascp.membership ORDER BY tenant_id").fetchall(),members)
            self.assertEqual(conn.execute("SELECT count(*) FROM qascp.graph_snapshot").fetchone()[0],0)
        self.assertEqual(lab.request().status_code,200)
        self.assertEqual(migrate(lab.migrator)["applied_versions"],[])


    def test_10_explicit_read_committed_transaction_is_required(self):
        snapshot = self.snapshot()
        with psycopg.connect(self.lab.connections[TENANTS[0]],autocommit=True) as conn:
            with self.assertRaises(GraphError):
                self.repository.save(conn,snapshot,self.scope,str(uuid4()))
            with conn.transaction():
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                with self.assertRaises(GraphError):
                    self.repository.save(conn,snapshot,self.scope,str(uuid4()))


if __name__ == "__main__":
    unittest.main()
