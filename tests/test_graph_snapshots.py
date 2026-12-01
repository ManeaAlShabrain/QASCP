"""Synthetic lifecycle/concurrency regression; no DB/HTTP authorization evidence."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import threading
import unittest

from src.qascp.graph_core import (Edge, GraphBudgetExceeded, GraphError,
                                 GraphUnavailable, Node, Query, Scope, Snapshot, neighborhood)
from src.qascp.graph_cursor import CursorKeys
from src.qascp.graph_snapshots import Snapshots


def uid(i):
    return f"00000000-0000-4000-8000-{i:012x}"


class SnapshotLifecycle(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.wall, self.tick = self.now.timestamp(), 1000.0
        self.store = Snapshots(clock=lambda: self.wall, monotonic=lambda: self.tick)
        self.scope = Scope(uid(1), uid(2), "current-policy-1")
        self.nodes = (Node(uid(10), "asset"), Node(uid(11), "identity"))
        self.edge = Edge(uid(20), uid(10), uid(11), "runs_as", uid(30), 0.5, self.now, self.now)
        self.snapshot = Snapshot(self.scope, uid(3), uid(4), "commit1", self.now, self.now,
                                 self.now+timedelta(seconds=300), self.nodes, (self.edge,))

    def add(self, snapshot=None):
        snapshot = snapshot or self.snapshot
        self.store.add(snapshot, snapshot.scope)
        return snapshot

    def test_scope_binding_and_missing_use_same_failure_without_evicting_owner(self):
        self.add()
        cases = [(uid(99), self.scope)]
        cases += [(uid(3), replace(self.scope, **change)) for change in
                  ({"tenant_id": uid(5)}, {"principal_id": uid(6)}, {"authorization_version": "revoked"})]
        messages = []
        for snapshot_id, scope in cases:
            with self.assertRaises(GraphUnavailable) as caught:
                self.store.get(snapshot_id, scope)
            messages.append(str(caught.exception))
        self.assertEqual(len(set(messages)), 1)
        self.assertIs(self.store.get(uid(3), self.scope), self.snapshot)

    def test_quota_counts_all_principals_and_concurrent_admission_is_atomic(self):
        barrier = threading.Barrier(24)
        def admit(index):
            scope = replace(self.scope, principal_id=uid(100+index))
            snapshot = replace(self.snapshot, snapshot_id=uid(200+index), scope=scope)
            barrier.wait(timeout=10)
            try:
                self.add(snapshot)
                return True
            except GraphBudgetExceeded:
                return False
        with ThreadPoolExecutor(max_workers=24) as pool:
            self.assertEqual(sum(pool.map(admit, range(24))), 20)
        # Tenant-local quota does not consume another tenant's allowance.
        other = replace(self.snapshot, scope=replace(self.scope, tenant_id=uid(5)))
        self.add(other)
        self.assertIs(self.store.get(uid(3), other.scope), other)

    def test_duplicate_identity_cannot_replace_live_content(self):
        self.add()
        with self.assertRaises(GraphUnavailable):
            self.add(replace(self.snapshot, commit_position="other"))
        self.assertEqual(self.store.get(uid(3), self.scope).commit_position, "commit1")

    def test_global_entry_bound_is_independent_of_per_tenant_quota(self):
        for index in range(100):
            self.add(replace(self.snapshot, scope=replace(self.scope, tenant_id=uid(1000+index))))
        with self.assertRaises(GraphBudgetExceeded):
            self.add()
        self.store.invalidate_tenant(uid(1000))
        self.add()
        self.assertIs(self.store.get(uid(3), self.scope), self.snapshot)

    def test_expiry_exact_boundary_reclaims_capacity_and_never_slides(self):
        self.add()
        self.wall += 299
        self.tick += 299
        self.assertIs(self.store.get(uid(3), self.scope), self.snapshot)
        self.wall += 1
        self.tick += 1
        with self.assertRaises(GraphUnavailable):
            self.store.get(uid(3), self.scope)
        later = self.now+timedelta(seconds=300)
        self.add(replace(self.snapshot, knowledge_cutoff=later, valid_at=later,
                         expires_at=later+timedelta(seconds=300)))

    def test_monotonic_expiry_works_with_stalled_wall_clock(self):
        self.add()
        self.tick += 300
        with self.assertRaises(GraphUnavailable):
            self.store.get(uid(3), self.scope)

    def test_clock_rollback_and_invalid_clock_clear_store_fail_closed(self):
        for clock in ("wall", "tick"):
            with self.subTest(clock=clock):
                self.setUp()
                self.add()
                setattr(self, clock, getattr(self, clock)-1)
                with self.assertRaises(GraphUnavailable):
                    self.store.get(uid(3), self.scope)
                setattr(self, clock, getattr(self, clock)+1)
                with self.assertRaises(GraphUnavailable):
                    self.store.get(uid(3), self.scope)
        for invalid in (float("nan"), float("inf"), True, "invalid"):
            self.setUp()
            self.add()
            self.wall = invalid
            with self.assertRaises(GraphUnavailable):
                self.store.get(uid(3), self.scope)
            self.wall = self.now.timestamp()
            with self.assertRaises(GraphUnavailable):
                self.store.get(uid(3), self.scope)

    def test_node_edge_and_observation_deletion_invalidate_whole_snapshot(self):
        for resource in (uid(10), uid(11), uid(20), uid(30)):
            with self.subTest(resource=resource):
                self.setUp()
                self.add()
                other = replace(self.snapshot, scope=replace(self.scope, tenant_id=uid(5)))
                self.add(other)
                self.store.invalidate_resources(uid(1), {resource})
                with self.assertRaises(GraphUnavailable):
                    self.store.get(uid(3), self.scope)
                self.assertIs(self.store.get(uid(3), other.scope), other)

    def test_principal_and_tenant_invalidation_preserve_unrelated_snapshots(self):
        self.add()
        other_actor = self.add(replace(self.snapshot, snapshot_id=uid(40), scope=replace(self.scope, principal_id=uid(6))))
        other_tenant = self.add(replace(self.snapshot, scope=replace(self.scope, tenant_id=uid(5))))
        self.store.invalidate_principal(uid(1), uid(2))
        with self.assertRaises(GraphUnavailable):
            self.store.get(uid(3), self.scope)
        self.assertIs(self.store.get(uid(40), other_actor.scope), other_actor)
        self.store.invalidate_tenant(uid(1))
        with self.assertRaises(GraphUnavailable):
            self.store.get(uid(40), other_actor.scope)
        self.assertIs(self.store.get(uid(3), other_tenant.scope), other_tenant)

    def test_capacity_rejection_does_not_evict_and_invalidation_releases_capacity(self):
        for index in range(100):
            scope = replace(self.scope, tenant_id=uid(1000+index))
            self.add(replace(self.snapshot, scope=scope))
        with self.assertRaises(GraphBudgetExceeded):
            self.add()
        self.store.invalidate_tenant(uid(1000))
        self.add()
        self.assertIs(self.store.get(uid(3), self.scope), self.snapshot)

    def test_total_reference_budget_bounds_dense_snapshots_and_reclaims_weight(self):
        nodes = tuple(Node(uid(10000+i), "asset") for i in range(10000))
        snapshot = replace(self.snapshot, nodes=nodes, edges=())
        for index in range(19):
            self.add(replace(snapshot, snapshot_id=uid(1000+index)))
        with self.assertRaises(GraphBudgetExceeded):
            self.add(snapshot)
        self.store.invalidate_resources(uid(1), {nodes[0].id})
        self.add(snapshot)

    def test_invalid_input_never_admits_or_invalidates_existing_snapshot(self):
        self.add()
        with self.assertRaises(GraphUnavailable):
            self.store.add(self.snapshot, replace(self.scope, authorization_version="stale"))
        with self.assertRaises(GraphUnavailable):
            self.add(replace(self.snapshot, snapshot_id=uid(60), knowledge_cutoff=self.now+timedelta(seconds=1),
                             valid_at=self.now+timedelta(seconds=1)))
        for resources in ([uid(10)], {"invalid"}, {uid(50000+i) for i in range(50001)}):
            with self.assertRaises((GraphError, ValueError)):
                self.store.invalidate_resources(uid(1), resources)
        self.assertIs(self.store.get(uid(3), self.scope), self.snapshot)

    def test_retained_snapshot_cursor_traversal_and_fresh_policy_denial(self):
        extra = replace(self.edge, id=uid(21), observation_id=uid(31))
        snapshot = self.add(replace(self.snapshot, edges=(self.edge, extra)))
        query = Query(uid(10), limit=1)
        keys = CursorKeys(clock=lambda: self.wall)
        args = (query, self.scope, {n.id for n in self.nodes}, {uid(20), uid(21)}, {uid(30), uid(31)}, self.now)
        first, last = neighborhood(snapshot, *args)
        token = keys.issue(snapshot, query, self.scope, last)
        retained = self.store.get(uid(3), self.scope)
        final, last = neighborhood(retained, *args, after=keys.verify(token, retained, query, self.scope))
        self.assertEqual([e["id"] for p in (first, final) for e in p["edges"]], [uid(20), uid(21)])
        self.assertIsNone(last)
        with self.assertRaises(GraphUnavailable):
            self.store.get(uid(3), replace(self.scope, authorization_version="policy2"))
        self.store.invalidate_resources(uid(1), {uid(31)})
        with self.assertRaises(GraphUnavailable):
            self.store.get(uid(3), self.scope)


if __name__ == "__main__":
    unittest.main()
