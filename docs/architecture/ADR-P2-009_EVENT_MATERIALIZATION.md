# ADR-P2-009 - Canonical event materialization after manual resolution

Proposed internal P2 candidate, 2026-12-06. Base merged57/main
b1cb8c657c854f4dcf366897676a71bfbff9292c. Scope: T2 event/domain prerequisite
of V2-P2-04/05, PRD-01/02/08/10, GOV-001..004, SEC-001..005,
ENG-001..003, P2-V01/02. Original QASCP design, code and fixtures; no new
external code, dependency, license or contract family is adopted.

## Decision

Add a separate event-materialization0.1 human POST/GET surface at
`/api/v2/observations/{observation_id}/event`. POST explicitly names the exact
immutable resolution_id; it cannot change mappings. Both operations reuse the
current MFA human membership, inventory:write, active connector membership and
registration, namespace grant, active canonical source and read+write ACL locks
of resolution0.1 before loading any observation or event. The complete resolved
reference set is rechecked against the original envelope and current same-source
typed resources on each write, read and replay. No partial identifiers/counts are
returned after revocation. Known-actor denials retain actual audit attribution.

One READ COMMITTED transaction serializes the observation, inserts a stable
event-kind resource registry row, its immutable event domain row and required
human audit. A mandatory trigger captures one event.materialized notification
and actual database-workload audit. Composite FKs bind tenant, observation,
connector, resolution, exact original payload digest, source, human audit,
correlation and outbox identity. Deferred ownership checks require exactly one
matching event domain row, no asset/identity/source-binding ownership and fixed
registry version1. Existing asset/identity ownership checks remain in force.
Migration008 leaves001..007 bytes intact and creates no historical events.

Only complete asset/identity resolutions are supported. Correction envelopes
return409 until correction/reconciliation semantics exist. Original timestamp
text, including precision and offset, is retained; source time is not knowledge
time or commit order. Exact opaque references, including NUL, remain encoded in
the immutable resolution links rather than PostgreSQL JSON text. Original
evidence claims are neither dereferenced nor verified: response evidence_state
is unavailable. Original intake and event projection_state stay pending.

Equivalent POST replay returns200 and the prior event; first creation returns201.
A different supplied resolution_id conflicts without returning prior identifiers.
Concurrent identical commands create one registry/domain/outbox effect. Missing
outbox capture, missing links, audit failure or registry/domain inconsistency
rolls back the whole new event. Replays revalidate required persisted facts.
Runtime audit is INSERT-only; event/domain and notification storage are immutable
SELECT/INSERT, with FORCE RLS, tenant-scoped references and no metadata-role
access. Private SQL credentials/application/DBA remain the documented trusted
boundary, not an end-user or source-level SQL sandbox.

## Compatibility and remaining work

Events have their own endpoint and domain ownership. They intentionally have no
inventory source_binding row: existing inventory and manual graph reads join
through that asset/identity-only table and cannot misinterpret events as
identities or expose unprojected nodes. Public inventory/resolution contracts,
dependency pins, image inputs and gates remain unchanged. The new contract and
its full offline validation are additive.

The outbox is durable capture, not dispatch or a processed consumer receipt.
No projection, graph claim, checkpoint, broker, worker or background task is
introduced. P3 resilience, P2 controlled graph projection, BANK-01 completion,
correction/rebind, retention and package/phase acceptance remain separate.
Existing review findings retain their separate re-review status. Required
supported cumulative tests and separate current-source reviews still apply.

Automatic creation during mapping would conflate declarations with domain
materialization. Treating an outbox append as projection would fabricate a
consumer effect. This explicit, atomic T2 boundary preserves both distinctions.
