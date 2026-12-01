# ADR-P2-005 - Authorized manual graph and current neighborhood API

2026-12-01. P2 / V2-P2-03; PRD-01/06/08/10; GOV-001..004;
SEC-001..005; ENG-001..003; P2-V01/02. Internal synthetic development only.
PR53 merged storage; merge is distinct from package/phase acceptance.

## Profile and provenance

Add an original separate manual-claim0.1 POST profile and the selected graph0.2
current-only neighborhood GET. Frozen observation/connector import contracts
remain unmounted. A manual statement is an explicitly attributed human claim,
not verified connector/original evidence. Current active human graph:write,
source read/write and endpoint source read permissions are mandatory. Relation,
qualifier, confidence, UUID endpoints and validity are explicit. The manual UTC
profile requires extended calendar/time syntax, uppercase T/Z and at most six
fractional digits; runtime and contract reject alternate ISO forms/precision.
Names and
identity metadata do not infer relationships or grant login permissions.

Migration004 stores original entity octets/SHA-256, actor/source, observation and
one claim per tenant/source/source-claim key. Same-tenant FKs bind actual endpoint
types, observation/source ownership and first audit. Identical octets replay
original IDs only after current authorization; different bytes conflict.
Create-only manual declarations do not implement connector intake, correction,
retraction, outbox or original-evidence verification. Those remain backlog work.
An explicit offline audited operator adds graph permissions to active humans;
no automatic promotions or nonhuman manual assertions are permitted.

## Policy, ordering and snapshots

HTTP authenticates existing OIDC; each operation locks current server membership
then current visible source/ACL rows in source-ID order. Authorization precedes
selection, counts and bounds. Root absent/invisible uses one404. An authorized
existing root with zero visible claims returns200 with only its root and unknown
projection state, independent of hidden-source claim existence. After current
root authorization, a cold projection is initialized at position zero in the
read transaction; a deferred FK binds its actual successful human read audit.
The tenant generation is server-random and remains stable when the first actual
manual assertion advances zero to one. Actual observation/claim rows continue
to come exclusively from authorized manual assertions. Pages retain unknown
projection state and make no external-source completeness claim.

This supersedes the initial candidate's503-on-uninitialized choice. That choice
made authorized read status depend on whether inaccessible sources had a claim,
violating resource noninterference despite preselection filtering. The correction
initializes auditable metadata without querying/counting hidden domain rows.
A fresh-DB real HTTPS test compares the same read-only principal/root before and
after an unrelated hidden-source assertion: identical status, authorized graph
and projection generation/state, with absent cursors/hidden IDs. Only random
snapshot identities and newly selected time/expiry are allowed to differ.

A SHA-256 policy stamp covers actual membership authorization version/permissions
and current visible source/ACL revisions/permissions. SQL joins filter endpoint
and observation provenance sources before traversal. Hidden intermediaries and
hidden observations cannot bridge visible nodes. DB RLS/FKs independently bind
tenant, source, observation and endpoint types. Existing bounds remain10001
visible nodes/50000 visible claims,10000 adjacency visits,200 edges/201 nodes per
page,300s expiry and20 live snapshots per tenant. Hidden rows do not consume
visible result budgets; exhausting a budget fails the whole operation.

Writers advance a tenant generation/position in the same audited transaction.
Readers SHARE-lock that state while materializing, preventing writers from
committing partial graph positions underneath them. Lock order: membership,
ordered policy sources, resources, graph state, snapshot quota/rows. No transaction
is retained between requests. Complete initial pages need no continuation row;
truncated pages are stored. Appended claims preserve frozen pages. Existing003
policy/inventory invalidation plus claim/observation UPDATE/DELETE and generation
deletion retire snapshots atomically. Continuation rechecks actual resources and
observation-backed claims, not cursor-supplied visibility.

The opaque HTTP cursor is snapshot_UUID~existing_signed_cursor. UUID is only a
bounded untrusted lookup selector. Derive current scope before lookup. Inner MAC
binds that exact snapshot, scope/query/generation/position/expiry and authenticates
before JSON parsing. Altered, expired or retired state requires409 restart.
Process-local keys retain existing rotation/restart behavior: single-worker
internal profile only; shared-worker keys remain pending. P2 rejects historical
selectors. No frozen graph/cursor schema is rewritten.

## Audit, errors and verification

Mutation, original observation, claim, state, snapshot and human operation audit
share a transaction. Known-member denials commit actual actor/type/version before
error response. Storage retains its actual database-workload audit separately.
Audit failure or uncertain commit cannot produce HTTP success. Existing five-
second operation budgets and bounded waits remain. Do not automatically retry
transport-ambiguous mutations; reconcile current authorization, source key/digest.

Original clean-room design uses QASCP's own accepted contracts/inventory model.
No external code/dependency/source/regulatory-rights adoption. Private SQL
credentials, application process and DBA remain trusted; compromise can fabricate
same-tenant data/audit. Enterprise custody/retention, field-level policy and
qualified independent human/production review remain later gates.

Require actual installed HTTPS/OIDC/PostgreSQL producer-to-page/audit, two-tenant
and provenance denial, signed pagination, frozen append, replay/conflict,
concurrent duplicate handling, graph read versus ACL revocation, audit rollback,
explicit operator grant and nonempty schema003 upgrade, plus cumulative checks.
CI and separate current-source reviews remain mandatory. No P2 exit is granted.
