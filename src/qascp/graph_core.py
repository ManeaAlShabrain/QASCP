"""Bounded in-process graph primitives, never an authorization or intake service.

An eventual trusted database adapter must authorize/materialize the immutable
input and revalidate current authority before EVERY call. This module has no
HTTP route, database access, fixture loading or implicit entity creation.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import math
from uuid import UUID


class GraphError(ValueError):
    """Invalid or unavailable internal input; callers must not expose details."""


class GraphUnavailable(GraphError):
    """Absent/invisible root, expired snapshot or changed authorization."""


class GraphBudgetExceeded(GraphError):
    """The entire operation failed; no partial result is a complete page."""


def uuid(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise GraphError("Canonical UUID required")
    return value


def instant(value):
    if not isinstance(value, datetime) or value.tzinfo != timezone.utc:
        raise GraphError("UTC datetime required")
    return value


def stamp(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 128 or not value.isascii()
            or not value.isprintable() or not value.strip()):
        raise GraphError("Invalid trusted authorization stamp")
    return value


@dataclass(frozen=True)
class Scope:
    tenant_id: str
    principal_id: str
    authorization_version: str

    def __post_init__(self):
        uuid(self.tenant_id)
        uuid(self.principal_id)
        stamp(self.authorization_version)


@dataclass(frozen=True)
class Node:
    id: str
    kind: str

    def __post_init__(self):
        uuid(self.id)
        if self.kind not in ("asset", "identity", "event"):
            raise GraphError("Unsupported P2 graph node")


@dataclass(frozen=True)
class Edge:
    id: str
    source_id: str
    target_id: str
    relation: str
    observation_id: str
    confidence: float
    valid_from: datetime
    recorded_at: datetime
    qualifier: str | None = None
    valid_to: datetime | None = None

    def __post_init__(self):
        for value in (self.id, self.source_id, self.target_id, self.observation_id):
            uuid(value)
        if self.relation not in ("owns", "runs_as", "accesses", "observed_on"):
            raise GraphError("Unsupported P2 relationship")
        if ((self.relation == "accesses" and self.qualifier not in ("entitlement", "observed_use"))
                or (self.relation != "accesses" and self.qualifier is not None)):
            raise GraphError("Invalid relationship qualifier")
        if type(self.confidence) not in (int, float) or not math.isfinite(self.confidence) or not 0 <= self.confidence <= 1:
            raise GraphError("Invalid confidence")
        instant(self.valid_from)
        instant(self.recorded_at)
        if self.valid_to is not None and instant(self.valid_to) <= self.valid_from:
            raise GraphError("Invalid half-open validity interval")


@dataclass(frozen=True)
class Query:
    root_id: str
    depth: int = 1
    limit: int = 100
    direction: str = "both"

    def __post_init__(self):
        uuid(self.root_id)
        if type(self.depth) is not int or not 1 <= self.depth <= 2:
            raise GraphError("Invalid depth")
        if type(self.limit) is not int or not 1 <= self.limit <= 200:
            raise GraphError("Invalid edge limit")
        if self.direction not in ("incoming", "outgoing", "both"):
            raise GraphError("Invalid direction")


@dataclass(frozen=True)
class Snapshot:
    scope: Scope
    snapshot_id: str
    generation_id: str
    commit_position: str
    knowledge_cutoff: datetime
    valid_at: datetime
    expires_at: datetime
    nodes: tuple[Node, ...]
    edges: tuple[Edge, ...]

    def __post_init__(self):
        if type(self.scope) is not Scope:
            raise GraphError("Trusted scope required")
        uuid(self.snapshot_id)
        uuid(self.generation_id)
        stamp(self.commit_position)
        instant(self.knowledge_cutoff)
        instant(self.valid_at)
        instant(self.expires_at)
        # P5 historical selectors cannot be enabled through this P2 engine.
        if self.valid_at != self.knowledge_cutoff or not 0 < (self.expires_at-self.knowledge_cutoff).total_seconds() <= 300:
            raise GraphError("Invalid P2 snapshot interval")
        if type(self.nodes) is not tuple or type(self.edges) is not tuple:
            raise GraphError("Immutable graph inputs required")
        if len(self.nodes) > 10001 or len(self.edges) > 50000:
            raise GraphBudgetExceeded("Snapshot input bound exceeded")
        if any(type(n) is not Node for n in self.nodes) or any(type(e) is not Edge for e in self.edges):
            raise GraphError("Typed graph inputs required")
        nodes = {n.id: n for n in self.nodes}
        if len(nodes) != len(self.nodes) or len({e.id for e in self.edges}) != len(self.edges):
            raise GraphError("Duplicate graph identity")
        pairs = {"owns": ("identity", "asset"), "runs_as": ("asset", "identity"), "accesses": ("identity", "asset"),
                 "observed_on": ("event", "asset")}
        for edge in self.edges:
            if edge.source_id not in nodes or edge.target_id not in nodes:
                raise GraphError("Unresolved endpoint")
            if (nodes[edge.source_id].kind, nodes[edge.target_id].kind) != pairs[edge.relation]:
                raise GraphError("Prohibited typed endpoint pair")
            if edge.recorded_at > self.knowledge_cutoff:
                raise GraphError("Knowledge cutoff violated")


def neighborhood(snapshot, query, current_scope, visible_nodes, visible_edges, visible_observations, now, *, after=None):
    """Return a page and its final (minimum-hop, edge-ID) ordering key.

    Visibility sets MUST come from the trusted adapter's fresh resource policy,
    never from request parameters or token claims. Authorization stamps include
    membership AND relevant source/resource/provenance policy revision. Sets are
    copied before use. No hidden intermediary or provenance participates in BFS.
    The adapter must authenticate `after` with graph_cursor before passing it.
    """
    if type(snapshot) is not Snapshot or type(query) is not Query or type(current_scope) is not Scope:
        raise GraphError("Typed query context required")
    instant(now)
    if current_scope != snapshot.scope or not snapshot.knowledge_cutoff <= now < snapshot.expires_at:
        raise GraphUnavailable("Restart authorized snapshot")
    sets = (visible_nodes, visible_edges, visible_observations)
    if any(type(s) not in (set, frozenset) for s in sets):
        raise GraphError("Trusted visibility sets required")
    vn, ve, vo = (frozenset(s) for s in sets)
    if len(vn)>10001 or len(ve)>50000 or len(vo)>50000:
        raise GraphBudgetExceeded("Visibility input bound exceeded")
    nodes = {n.id: n for n in snapshot.nodes if n.id in vn}
    if query.root_id not in nodes:
        raise GraphUnavailable("Root unavailable")
    adjacency = {}
    for edge in snapshot.edges:
        if (edge.id not in ve or edge.observation_id not in vo or edge.source_id not in nodes or edge.target_id not in nodes
                or edge.valid_from > snapshot.valid_at or (edge.valid_to is not None and snapshot.valid_at >= edge.valid_to)):
            continue
        if query.direction in ("both", "outgoing"):
            adjacency.setdefault(edge.source_id, []).append((edge, edge.target_id))
        if query.direction in ("both", "incoming"):
            adjacency.setdefault(edge.target_id, []).append((edge, edge.source_id))
    frontier, visited, found = {query.root_id}, {query.root_id}, {}
    inspected = 0
    for hop in range(1, query.depth+1):
        following = set()
        for node in sorted(frontier):
            for edge, target in adjacency.get(node, ()):
                inspected += 1
                if inspected > 10000:
                    raise GraphBudgetExceeded("Traversal budget exceeded")
                found.setdefault(edge.id, (hop, edge))
                if target not in visited:
                    following.add(target)
        visited.update(following)
        frontier = following
    ordered = sorted(found.values(), key=lambda x: (x[0], x[1].id))
    if after is not None:
        if (type(after) is not tuple or len(after) != 2 or type(after[0]) is not int
                or not 1 <= after[0] <= query.depth):
            raise GraphError("Invalid internal continuation")
        uuid(after[1])
        if not any((h, e.id) == after for h, e in ordered):
            raise GraphUnavailable("Restart authorized snapshot")
        ordered = [(h,e) for h,e in ordered if (h,e.id)>after]
    ids, selected, last = {query.root_id}, [], None
    for hop, edge in ordered:
        endpoints = {edge.source_id, edge.target_id}
        if len(selected) >= query.limit or len(ids | endpoints)>201:
            break
        ids.update(endpoints)
        selected.append(edge)
        last = (hop, edge.id)
    truncated = len(selected) < len(ordered)
    if truncated and last is None:
        raise GraphBudgetExceeded("Page cannot advance")
    def iso(value):
        return value.isoformat().replace("+00:00", "Z")
    edges = []
    for e in selected:
        value = {"id": e.id, "source_id": e.source_id, "target_id": e.target_id, "relation": e.relation,
                 "observation_id": e.observation_id, "confidence": e.confidence,
                 "valid_from": iso(e.valid_from), "recorded_at": iso(e.recorded_at)}
        if e.qualifier is not None:
            value["qualifier"] = e.qualifier
        if e.valid_to is not None:
            value["valid_to"] = iso(e.valid_to)
        edges.append(value)
    page = {"contract_version": "0.2", "tenant_id": snapshot.scope.tenant_id, "root_id": query.root_id,
            "nodes": [{"id": i, "kind": nodes[i].kind} for i in sorted(ids)], "edges": edges,
            "snapshot": {"snapshot_id": snapshot.snapshot_id, "generation_id": snapshot.generation_id,
                         "knowledge_cutoff": iso(snapshot.knowledge_cutoff), "valid_at": iso(snapshot.valid_at),
                         "expires_at": iso(snapshot.expires_at), "projection_state": "unknown"}, "truncated": truncated}
    return page, last if truncated else None
