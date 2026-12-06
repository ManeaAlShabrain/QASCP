# ADR-P2-010 - Controlled durable event projection

Proposed internal P2 candidate2026-12-06. Base merged58/main
bfcfdaa92736f7e37fcc6fadf7226fb245de8bfe. V2-P2-03/04/05,
PRD-01/02/08/10, GOV-001..004, SEC-001..005, ENG-001..003,
P2-V01/02. Original QASCP design/code/fixtures. No external implementation,
dependency or license is adopted; preserved neighborhood0.2 and consumer
receipt2.0 are used without rewriting their contracts.

## Decision and identities

Provide a synchronous operator-controlled CLI, not a broker/background worker.
Its private configuration supplies a TLS-verified existing tenant SQL login,
tenant selector, canonical event_id and explicitly declared confidence. SQL
authentication and bound_tenant must match before tenant access. An offline
projection-authorize action versions a separate connector/source grant to that
actual db:qascp_t_* workload. No human membership permissions are added. The
existing application/tenant SQL credential/DBA trusted boundary remains explicit;
this is not process separation from the application sharing that private login.

Before loading payloads the projector locks/revalidates current connector
membership/registration, immutable namespace source, active source and current
workload grant. Complete immutable resolution, typed canonical resources, event
ownership and actual outbox notification are checked. Mapping is still a human
declaration and original evidence remains unavailable. Only event-to-asset
observed_on associations are projected; identity references remain source
context and do not invent an asset/identity relationship. At least one asset is
required. Source timestamps must be nonfuture RFC3339 instants exactly
representable at microsecond precision; otherwise work stays pending with an
explicit error rather than rounding or inventing valid time. Original text is
retained unchanged. Confidence is an explicit operator declaration, not measured
certainty or original evidence verification.

## Atomic effects and replay

One READ COMMITTED transaction serializes the canonical event, rechecks the
exact same input/confidence, advances the existing tenant graph generation's
monotonic position, and commits all typed observed_on edges, a processed
consumer-receipt2.0 and actual database-workload graph audit. A deferred complete
projection check prevents missing edges or a receipt/checkpoint without effects.
The receipt event_id is the actual materialized-event outbox notification UUID,
not the canonical event resource UUID. Logical consumer/version/purpose/input
version are fixed in this profile. Identical retries retain one processed effect
and append a duplicate receipt referring to that processed receipt with the same
logical key. Different declared confidence conflicts. Invalid or unauthorized
work receives no processed receipt and cannot advance graph position. A commit
response loss requires retrying the same event/confidence; no volatile ack is a
completion claim. Required audit failure rolls back the entire transaction.

## Authorized graph reads and compatibility

Add event nodes and typed observed_on edges to the existing bounded traversal,
cursor and immutable snapshot engine. Event visibility additionally requires
current inventory:write human membership, source read/write ACL, explicit human
namespace grant, active connector membership/registration and active projector
grant. These current scopes/versions enter the snapshot authority digest before
data/counts/expansion. No hidden event becomes a connecting intermediary.
Source/namespace/connector/projector revocation invalidates or restarts affected
pages; old snapshots never silently acquire later projected events. Ordinary
manual inventory/graph authorization remains intact. Event projections carry
their own provenance; they are not forged manual observations or graph claims.

Graph state is locked before assembling a first-page snapshot to prevent mixed
node/edge/checkpoint reads during concurrent projection. New committed inserts
can appear only in fresh snapshots. Existing asset/identity snapshots remain
decodable; future unsupported kinds/relations remain rejected. Inventory and
event0.1 APIs retain their meanings. T1/event receipts stay pending because they
describe capture; graph snapshots retain unknown global lag/completeness. A
specific processed receipt proves only this association projection.

Migration009 is additive;001..008 stay byte-identical. FORCE RLS and composite
tenant/provenance references apply. Runtime projections/receipts/edges are
immutable SELECT/INSERT; grants are operator-only. Existing and provisioned roles
receive matching privileges. No historical event is backfilled or processed by
migration. Bounded real-component tests and current-source separate reviews remain
required. P3 broker resilience, source correction/rebind, rebuild/reconciliation,
retention, complete BANK-01/command center and package/phase acceptance remain
separate. No operational, customer, production, regulatory or rights clearance
is asserted. Existing review findings retain their separate re-review states.

Pre009 manual producer operation remains supported during actual populated
upgrade tests: only coherent absence of both new projection storage and scope
function selects the legacy manual path/policy digest. An inconsistent new
capability, failed current authority lookup or data query fails closed. This is
explicit schema compatibility, not a failed-query empty-data fallback.

The controlled connection reuses the existing HTTP pool restricted-role admission
on every attempt: unsafe role flags, memberships or owned relations deny access
before tenant payloads. Login/tenant equality alone is not sufficient admission.
