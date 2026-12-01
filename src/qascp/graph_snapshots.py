"""Bounded process-local snapshot lifecycle, not a persistence/authorization service.

Only a trusted adapter may call this module, AFTER current membership and resource
authorization. Its scope stamp must cover every relevant policy revision. Restart
loses all snapshots; quotas are per process, not deployment-wide. There is no HTTP
entry point, fixture producer, audit claim, or database permission in this module.
"""

from dataclasses import dataclass
import math
import threading
import time

from .graph_core import (GraphBudgetExceeded, GraphError, GraphUnavailable,
                         Scope, Snapshot, uuid)


@dataclass(frozen=True)
class _Entry:
    snapshot: Snapshot
    deadline: float
    weight: int


class Snapshots:
    """Thread-safe immutable snapshots with fail-closed local retention bounds.

    A tenant can hold at most20 snapshots across ALL its principals. Process caps
    are100 snapshots and200000 total node/edge/entry references. Exhaustion denies
    admission without evicting another active snapshot or revealing counts. Both
    wall time and a monotonic deadline expire entries. A backwards clock change
    clears the store and rejects that operation; expired state cannot revive.
    """

    def __init__(self, *, clock=time.time, monotonic=time.monotonic):
        self._clock = clock
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._entries = {}
        self._weight = 0
        self._last_wall = None
        self._last_tick = None

    def _drop(self, key):
        self._weight -= self._entries.pop(key).weight

    def _now(self):
        # All calls occur under the same lock, including the clock observations.
        wall, tick = self._clock(), self._monotonic()
        valid = all(type(v) in (int, float) and math.isfinite(v) for v in (wall, tick))
        rollback = valid and ((self._last_wall is not None and wall < self._last_wall)
                              or (self._last_tick is not None and tick < self._last_tick))
        if not valid or rollback:
            self._entries.clear()
            self._weight = 0
            self._last_wall = wall if valid else None
            self._last_tick = tick if valid else None
            raise GraphUnavailable("Restart authorized snapshot")
        self._last_wall, self._last_tick = wall, tick
        for key, entry in tuple(self._entries.items()):
            if wall >= entry.snapshot.expires_at.timestamp() or tick >= entry.deadline:
                self._drop(key)
        return wall, tick

    @staticmethod
    def _scope(scope):
        if type(scope) is not Scope:
            raise GraphError("Trusted current scope required")

    def add(self, snapshot, current_scope):
        """Admit an already authorized materialization; never replace an identity."""
        self._scope(current_scope)
        if type(snapshot) is not Snapshot:
            raise GraphError("Typed snapshot required")
        if snapshot.scope != current_scope:
            raise GraphUnavailable("Restart authorized snapshot")
        with self._lock:
            wall, tick = self._now()
            if not snapshot.knowledge_cutoff.timestamp() <= wall < snapshot.expires_at.timestamp():
                raise GraphUnavailable("Restart authorized snapshot")
            key = (current_scope.tenant_id, snapshot.snapshot_id)
            if key in self._entries:
                raise GraphUnavailable("Restart authorized snapshot")
            count = sum(t == current_scope.tenant_id for t, _ in self._entries)
            weight = 1+len(snapshot.nodes)+len(snapshot.edges)
            if count >= 20 or len(self._entries) >= 100 or self._weight+weight > 200000:
                raise GraphBudgetExceeded("Snapshot capacity unavailable")
            self._entries[key] = _Entry(snapshot, tick+snapshot.expires_at.timestamp()-wall, weight)
            self._weight += weight

    def get(self, snapshot_id, current_scope):
        """Recheck fresh scope before returning any retained input to traversal.

        Callers must derive current_scope from current trusted policy, never the
        cursor. Missing, wrong tenant/principal/policy, expired and invalidated
        state intentionally use the same public-neutral failure.
        """
        self._scope(current_scope)
        uuid(snapshot_id)
        with self._lock:
            self._now()
            entry = self._entries.get((current_scope.tenant_id, snapshot_id))
            if entry is None or entry.snapshot.scope != current_scope:
                raise GraphUnavailable("Restart authorized snapshot")
            return entry.snapshot

    def invalidate_tenant(self, tenant_id):
        """Trusted policy adapter hook; invalidate all principals/generations."""
        uuid(tenant_id)
        with self._lock:
            self._now()
            for key in tuple(self._entries):
                if key[0] == tenant_id:
                    self._drop(key)

    def invalidate_principal(self, tenant_id, principal_id):
        """Trusted membership revocation hook; other tenants remain unaffected."""
        uuid(tenant_id)
        uuid(principal_id)
        with self._lock:
            self._now()
            for key, entry in tuple(self._entries.items()):
                if key[0] == tenant_id and entry.snapshot.scope.principal_id == principal_id:
                    self._drop(key)

    def invalidate_resources(self, tenant_id, resource_ids):
        """Invalidate entire snapshots touching deleted/restricted provenance.

        IDs include nodes, claims AND observations. Removing one row from a
        retained snapshot would change pagination semantics, so invalidate the
        complete snapshot. The trusted adapter must also change its policy stamp
        and coordinate deletion/revocation transactionally before publishing it.
        """
        uuid(tenant_id)
        if type(resource_ids) not in (set, frozenset) or len(resource_ids) > 50000:
            raise GraphError("Bounded trusted resource IDs required")
        resources = frozenset(resource_ids)
        for resource_id in resources:
            uuid(resource_id)
        with self._lock:
            self._now()
            for key, entry in tuple(self._entries.items()):
                if key[0] != tenant_id:
                    continue
                snapshot = entry.snapshot
                if (any(n.id in resources for n in snapshot.nodes)
                        or any({e.id, e.source_id, e.target_id, e.observation_id} & resources
                               for e in snapshot.edges)):
                    self._drop(key)
