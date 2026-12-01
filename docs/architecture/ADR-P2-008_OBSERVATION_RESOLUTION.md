# ADR-P2-008 — Authorized manual source-reference resolution

Proposed internal P2 candidate; base merged56/e1d8c20e5e9eb5e5997886aae5b6d50f0105d8d3.
Scope: the source-resolution prerequisite in V2-P2-04/05, PRD-01/02/08/10,
GOV-001..004, SEC-001..005, ENG-001..003, P2-V01/02. Original QASCP design,
code and tests; no external implementation, dependency or licence is adopted.

## Decision

An offline resolution-authorize operator binds a connector namespace to one
existing canonical inventory source and explicitly authorizes a human resolver.
The source assignment is immutable in this profile. The actor must remain an
active user with inventory:write and current read+write access to that source;
namespace authority alone does not grant inventory visibility. No membership
permission is automatically added. Separate namespace grants carry their own
active flag and expected version. The operator's actual database workload audit
is atomic with scope/grant changes.

New separately versioned resolution0.1 POST/GET interfaces use the existing MFA
user profile. Current human membership, connector membership/registration,
namespace grant and inventory source/ACL are locked and revalidated for every
write, read and replay. Authorization precedes loading the observation envelope
or any mapping. The lock order is human membership, connector membership,
registration, source/ACL, immutable scope/grant, resources, then namespace
advisory serialization. Administrative grant/revocation follows compatible
locks and bounded waits. Reads return no partial identifiers/counts when access
is missing. No raw observation payload is exposed.

The request explicitly maps every observed (kind, source_id) to an existing
same-tenant asset/identity in that one inventory source. Names never merge
records. Source strings preserve exact Unicode scalar UTF-8, including NUL.
The command digest covers sorted typed bindings; ordering/JSON whitespace do
not change its logical identity. These are authorized manual declarations,
not independent verification of external identity or original evidence.

One READ COMMITTED transaction commits immutable namespace mappings, a complete
observation resolution and its links, and the actual human audit. Source-key
rebinding, incomplete/mismatched resources or a different resolution at the same
observation fails atomically. Concurrent identical requests produce one
resolution. Identical replay and GET reauthorize current rights. Failed required
audit rolls back all effects. Resources of unsupported finding/AI kinds remain
unresolved; no success is fabricated. Incomplete work returns409.

All mappings for a connector live in its one assigned inventory source. This
prevents namespace conflicts/counts from revealing mappings to resources in a
different inaccessible source. Binding/link composite FKs enforce that source,
kind, resource, tenant, connector and observation provenance agree. FORCE RLS
and immutable runtime privileges apply; private SQL credentials/application/DBA
retain the existing trusted boundary.

## Compatibility and alternatives

Migration007 preserves001..006 and original observations/outbox/events. The
intake receipt remains pending: resolving names is not graph/event projection,
consumer completion, evidence verification or source completeness. Consumer
receipt2.0 is not adopted or counterfeited by this human mapping workflow.
Corrections, rebinds, cross-source canonicalization, delivery, worker authority,
projection/checkpoints and BANK-01 remain separately scoped work. No broker or
later phase is started.

Implicit display-name matching would invent identity; arbitrary cross-source
mapping would complicate hidden-conflict inference. This bounded explicit
single-source profile gives attributable, current-authorized mappings without
either behavior. It introduces original resolution OpenAPI0.1 alongside frozen
contracts. Supported-platform cumulative tests and exact-source separate review
remain required; no package/phase or production/rights acceptance is recorded.
