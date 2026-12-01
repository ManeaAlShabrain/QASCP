"""Trusted PostgreSQL storage only; no graph producer or HTTP authorization.

The caller supplies a fresh policy scope and an explicit transaction. Commit
before publishing success or a denied read. All graph materialization/policy
locks must precede storage. No fixtures, token claims or network API are used.
"""

from uuid import uuid4

from psycopg.pq import TransactionStatus

from .graph_core import GraphError, Scope, Snapshot, uuid
from .graph_snapshot_codec import decode, encode


class PostgresSnapshots:
    @staticmethod
    def _prepare(conn, scope, correlation):
        if type(scope) is not Scope:
            raise GraphError("Trusted current scope required")
        uuid(correlation)
        if conn.info.transaction_status != TransactionStatus.INTRANS:
            raise GraphError("Explicit caller transaction required")
        conn.execute("SET LOCAL statement_timeout='2500ms'")
        conn.execute("SET LOCAL lock_timeout='1000ms'")
        conn.execute("SET LOCAL idle_in_transaction_session_timeout='3000ms'")
        bound, isolation = conn.execute("SELECT qascp_meta.bound_tenant()::text,current_setting('transaction_isolation')").fetchone()
        if bound != scope.tenant_id:
            raise GraphError("Connection tenant mismatch")
        if isolation != "read committed":
            raise GraphError("Unsupported snapshot transaction isolation")
        conn.execute("SELECT set_config('qascp.tenant_id',%s,true)", (scope.tenant_id,))
        conn.execute("SELECT set_config('qascp.snapshot_correlation',%s,true)", (correlation,))

    def save(self, conn, snapshot, current_scope, correlation):
        if type(snapshot) is not Snapshot or snapshot.scope != current_scope:
            raise GraphError("Fresh matching snapshot scope required")
        raw = encode(snapshot)
        self._prepare(conn, current_scope, correlation)
        conn.execute("INSERT INTO qascp.graph_snapshot(tenant_id,snapshot_id,principal_id,authorization_version,"
                     "knowledge_cutoff,expires_at,payload) VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb)",
                     (current_scope.tenant_id, snapshot.snapshot_id, current_scope.principal_id,
                      current_scope.authorization_version, snapshot.knowledge_cutoff, snapshot.expires_at, raw))

    def load(self, conn, snapshot_id, current_scope, correlation):
        """Return None for unavailable state; caller commits its denied audit."""
        uuid(snapshot_id)
        self._prepare(conn, current_scope, correlation)
        member = conn.execute("SELECT active,actor_type,permissions FROM qascp.lock_graph_member(%s,%s)",
                              (current_scope.tenant_id, current_scope.principal_id)).fetchone()
        row = None
        if member and member[0] and member[1] == "user" and "graph:read" in member[2]:
            conn.execute("DELETE FROM qascp.graph_snapshot WHERE tenant_id=%s AND snapshot_id=%s "
                         "AND principal_id=%s AND authorization_version=%s AND expires_at<=clock_timestamp()",
                         (current_scope.tenant_id, snapshot_id, current_scope.principal_id,
                          current_scope.authorization_version))
            row = conn.execute("SELECT payload_text FROM qascp.lock_graph_snapshot(%s,%s,%s,%s)",
                               (current_scope.tenant_id, snapshot_id, current_scope.principal_id,
                                current_scope.authorization_version)).fetchone()
        snapshot = decode(row[0]) if row else None
        if snapshot is not None and (snapshot.scope != current_scope or snapshot.snapshot_id != snapshot_id):
            raise GraphError("Stored binding mismatch")
        conn.execute("INSERT INTO qascp.graph_snapshot_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,"
                     "authorization_version,action,resource_type,resource_id,outcome,correlation_id) "
                     "VALUES (%s,%s,'1.0','db:'||session_user,'workload','snapshot-storage-policy-0.1',"
                     "'graph.snapshot.read','graph_snapshot',%s,%s,%s)",
                     (current_scope.tenant_id, str(uuid4()), snapshot_id, "succeeded" if snapshot else "denied", correlation))
        return snapshot

    def discard(self, conn, snapshot_id, current_scope, correlation):
        uuid(snapshot_id)
        self._prepare(conn, current_scope, correlation)
        conn.execute("DELETE FROM qascp.graph_snapshot WHERE tenant_id=%s AND snapshot_id=%s AND principal_id=%s "
                     "AND authorization_version=%s", (current_scope.tenant_id, snapshot_id,
                     current_scope.principal_id, current_scope.authorization_version))
