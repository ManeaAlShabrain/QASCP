# P2 durable graph snapshot storage candidate

2026-12-01. Active P2 / V2-P2-03. Base `c2eb8c7` plus the existing local lifecycle
continuation and this working-tree change. Internal synthetic development only;
implementation candidate, not accepted or remotely verified.
The package candidate is0.3.0; existing versioned HTTP contracts remain unchanged.

Requirements: PRD-01/06/10; GOV-001..004; SEC-001..005; ENG-001..003; P2-V01/02.
Design: [ADR-P2-004](../architecture/ADR-P2-004_DURABLE_SNAPSHOTS.md).
Actual local commands and input hashes: [storage evidence](evidence/graph-snapshot-storage-local-2026-12-01.json).
The [preceding process-local evidence](P2_GRAPH_SNAPSHOTS.md) remains historical
with its original file hashes and limitations.

## Changed interfaces and criteria

`PostgresSnapshots.save/load/discard` is a trusted internal storage interface.
Its caller must supply a fresh policy scope and a role-bound connection inside
an explicit READ COMMITTED transaction, preserve the existing total operation
deadline, and commit before producing any response. `load` returns None for
unavailable state so the denied workload audit can commit before error handling.
Wrong-connection tenant binding or unsupported transaction mode fails closed.
It does not retain a transaction between requests or manage OIDC authentication.

The original internal codec checks complete typed bindings, parallel claims,
canonical UTC, referential closure and duplicate fields, with at most16MiB
encoded JSON,10001 nodes and50000 claims. PostgreSQL independently limits its
JSONB text to16MiB; its formatting can make that bound stricter than compact JSON.
Inputs at the core's higher object-count bounds may therefore be rejected here.

Migration003 adds forced-RLS tenant tables and same-tenant membership FK. Runtime
has no snapshot UPDATE or audit read/update/delete/truncate permissions. Quota is
enforced in the DB insert trigger with a tenant transaction advisory lock: max20
live snapshots across principals/connections/workers. READ COMMITTED is required
so each post-lock quota query obtains fresh state; other isolation profiles fail.
Snapshots cannot overwrite a live identity. Admission and explicit authorized
expired lookup prune expired rows; persisted deletion prevents their later reuse
as the same retained state. Database expiry uses the trusted PostgreSQL clock,
not the prior local module's monotonic-clock guarantee. Significant DB clock
correction requires operational invalidation before enabling public traversal.

Snapshot insert/delete and their required audit are one transaction. Workload
actor is the actual database session principal, never a fabricated human. Where
the existing inventory/operator path supplies no snapshot correlation, automatic
invalidation generates a UUID; the snapshot audit does not claim a correlation
to the original HTTP request. Reads explicitly append succeeded/denied workload
audit. Audit failure prevents a successful storage operation or policy mutation
which required snapshot invalidation. There is no background expiry scheduler;
expiry is checked on access and pruned on access/admission.

Membership changes invalidate that principal's retained snapshots. Source ACL
changes invalidate the affected principal's snapshots; source, binding, registry,
asset and identity changes conservatively invalidate all snapshots in that tenant.
These are atomic database triggers, including offline operator modifications.
Earlier migrations001/002 bytes are preserved. Operator provisioning supplies
the same storage grants as upgrade, with no automatic graph:read human grant.
The existing inventory-upgrade test now compares exact installed migration names
instead of freezing the previous two-migration count.

## Verification status and blockers

Seven original codec tests exercise corruption, bounds and complete roundtrip.
Ten installed-artifact PostgreSQL tests are written for actual persistence,
workload audit, deny scope, concurrent quota, audit outages, revocation,
inventory-change rollback, RLS/privileges, expiry, schema002 upgrade and explicit
transaction requirements. They are collected by the existing integration job;
no CI policy or required check has been relaxed. They require the supported Linux
installed wheel and disposable TLS PostgreSQL harness. They have NOT passed in
this Windows session. Missing validator/runtime modules, Docker and a supported
Linux environment remain explicit environment blockers, not skipped passes.

This repository is not a trusted graph producer/materializer. Stored node and
observation existence/source permissions are not yet established by this slice;
the future adapter must hold current membership and source/resource locks before
quota/storage locks, derive the policy stamp from current server state and verify
every observation reference. Saving a stale scope after a source-policy change
must be prevented by that adapter's locking/version checks. Private SQL
credentials remain trusted: compromise can read/fabricate same-tenant data/audit,
as in the preceding inventory profile. DB administrators remain privileged roots.

No graph HTTP endpoint, shared cursor-key distribution, observation intake,
provenance producer, BANK-01 integration, package acceptance, production access
or P2 phase exit is delivered or claimed. Public traversal remains unmounted
until those current-policy and provenance requirements are actually integrated.

## الحالة العربية

أُضيف تنفيذ مرشح لتخزين اللقطات في PostgreSQL مع عزل المستأجرين، وحدّ عشرين
لقطة، والتدقيق والإبطال داخل المعاملة. نجحت اختبارات الترميز المحلية فقط؛
اختبارات قاعدة البيانات والتكامل ما زالت معلّقة على البيئة المدعومة.
لم تُضف واجهة رسم بياني عامة، ولم تُعتمد الحزمة أو يُسجّل خروج P2.
