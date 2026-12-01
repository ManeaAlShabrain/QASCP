# ADR-P2-006 — Atomic manual-claim outbox capture

Status: proposed internal P2 implementation; package and phase acceptance pending.
Base: merged PR54, main34959bf959fe7951e6882bcb69453ab8f3e857fe.
Scope: the producer-transaction portion of V2-P2-04, PRD-02/08/10,
GOV-001..004, SEC-001..005, ENG-001..003, P2-V01/02.

## Decision and provenance

This is original QASCP design and SQL using the project's preserved
[outbox-event1.0](../../contracts/qascp-2/outbox-event.schema.json).
No external source, interface, fixture, dependency, or license is adopted.
The subsequent required image scan exposed an existing OpenSSL dependency
finding. This PR also freezes the official Alpine3.5.10-r0 security update
under its existing Apache-2.0 license and byte-identical upstream notice;
source/hash discovery and failed-candidate history are retained in the linked
verification record. This adds no new dependency family or interface design.
The existing manually declared observation and graph claim remain the source
records. An AFTER INSERT claim trigger appends one event and its restricted
workload audit in the same PostgreSQL transaction. A new same-tenant composite
reference binds claim, observation, and the original payload digest. The
event's producer is the actual database login, while its linked original
request audit retains the authenticated human actor. These identities are
distinct. The wire event uses the preserved1.0 fields and an internal
`urn:qascp:manual-observation:<UUID>` reference, not a public retrieval URL.

The event has aggregate type graph_claim, version1, and type
graph.manual.asserted. It is a manual declaration notification; it does not
certify original evidence or imply broker delivery, projection completion,
source completeness, or a compromise finding. The invoker-security document
view serializes the actual event into outbox-event1.0 with UTC timestamps.
No public enumeration or payload-resolution endpoint is added.

The runtime producer verifies that its newly inserted claim has a matching
outbox record before advancing state. A missing migration, disabled capture
trigger, failed event insert, failed workload audit, or failed original human
audit yields no successful new assertion. The whole transaction rolls back.
Identical replay retains the original claim and creates no additional event;
changed-octet replay remains409 after current authorization. No network call or
dual write occurs inside this transaction. Captured events remain durable
while a downstream service is absent.

## Upgrade and privilege boundary

Migration005 is additive. Accepted001..004 bytes remain unchanged. Existing
facts and their audits are retained without inventing retroactive events.
Identical replay of a pre005 claim remains200 and does not manufacture an
event. New assertions after005 require atomic capture. A historical event
backfill would need a separately authorized reconciliation design.

The tables use tenant-bound FORCE RLS and same-tenant foreign keys. The
application login has SELECT/INSERT on the event and INSERT-only on its audit;
it cannot update/delete/truncate either record or read its audit. Metadata
administration receives no tenant access. Provisioning after005 and upgrade
of existing mapped tenant roles receive matching grants; no human permission
is automatically granted. Runtime SQL credentials, the application process,
and the DBA retain the documented trusted boundary: a compromised private
tenant SQL credential can forge same-tenant data. This change does not assert
source-level SQL isolation against such a compromise. The application still
reauthorizes current membership and source access before domain changes.

## Alternatives and remaining work

Direct publication before commit risks an event without a domain fact;
publication after commit without a durable row can lose an event on a crash.
An application-only optional append can be accidentally omitted. A database
trigger plus producer-side existence check makes the new-fact invariant fail
closed and allows existing replay semantics to remain intact.

This slice implements capture only. External observation/connector intake,
delivery credentials and current workload reauthorization, claim/ack leases,
delivery and consumer receipts, retries/dead-letter/operator replay, retention
and reconciliation remain separate work. P3 broker/projection resilience is
not started. No placeholder dispatcher or fake delivery state is shipped.
Required real-component regressions and source-bound CI are documented in
[the verification record](../verification/P2_MANUAL_OUTBOX.md). Separate reviews
and owner acceptance under the existing assurance process remain required.
