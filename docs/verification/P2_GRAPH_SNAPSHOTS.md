# P2 graph snapshot lifecycle continuation

2026-12-01. V2-P2-03, Internal Development Readiness implementation candidate.
Base revision: `c2eb8c7` on `p2/graph-core`; results apply to that base plus the
working-tree files recorded in the [local evidence](evidence/graph-snapshot-lifecycle-local-2026-12-01.json),
not an unchanged committed artifact. P2 remains in progress, pending review.

Scope: PRD-01/06/10; GOV-001..004; SEC-001..005; ENG-001..003; P2-V01/02.
The [design and limits](../architecture/ADR-P2-003_GRAPH_CORE.md) remain controlling.
Affected interface: new trusted internal `graph_snapshots.Snapshots`; earlier
graph core/cursor modules are consumed without changing their contracts. No
HTTP route, database migration, dependency or handbook policy changes.

## Acceptance criteria for this internal slice

- Admission enforces20 snapshots per tenant across principals under concurrent
  calls, with100 process entries and200000 node/edge/entry references maximum.
- A live snapshot identity cannot be overwritten. Capacity denial leaves other
  snapshots intact; expiry/invalidation releases capacity.
- Lookup binds a fresh trusted scope to tenant, principal and authorization
  version. Wrong scope, absent, expired and invalidated snapshots fail uniformly.
- Expiry does not slide with reads. Monotonic expiry handles a stalled wall
  clock; backwards/invalid clocks clear retained state and fail closed.
- Trusted tenant/principal/resource invalidation retires whole snapshots,
  including snapshots referencing an affected observation. Other tenants survive.
- Retained snapshots compose with signed cursor pagination; policy changes or
  provenance invalidation deny subsequent lookup.

Original synthetic tests stay outside runtime. Thirteen lifecycle tests exercise
these criteria, including24 concurrent admissions, and the existing19 graph
core/cursor tests provide regression. The installed-wheel test now exercises
retention, continued cursor traversal and observation invalidation before its
existing page/cursor contract checks complete. That test still needs supported
installed-artifact execution; editing it does not establish a passing result.

## Verification and remaining work

Local Windows PowerShell/CPython3.14.4 results are recorded with actual commands
and input hashes in the linked JSON. Missing validators remain failures, and
the supported Linux installed-wheel/HTTPS/OIDC/PostgreSQL/scanning gate remains
unexecuted for this working tree. No supported-platform green-gate claim is made.

This store is per process and loses state on restart. It is not durable storage,
deployment-wide quota enforcement, current-policy authentication, or automatic
revocation delivery. Real same-tenant observation provenance, graph producer,
PostgreSQL materialization, transactionally coordinated invalidation/audit, HTTP
authorization and current-source separate reviews remain required. No P2 package
acceptance or phase exit is recorded by this change.
