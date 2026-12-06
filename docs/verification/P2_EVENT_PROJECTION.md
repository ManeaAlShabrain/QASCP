# P2 controlled event projection candidate

2026-12-06; synthetic internal development only. Base merged
[PR58](https://github.com/ManeaAlShabrain/QASCP/pull/58) at
bfcfdaa92736f7e37fcc6fadf7226fb245de8bfe. Previous source64bfc13 passed292
tests, bounded scans and gate in run47685873294; merge is not package acceptance.
P2 remains active with exit unapproved.

Scope: V2-P2-03/04/05, PRD-01/02/08/10, GOV-001..004, SEC-001..005,
ENG-001..003, P2-V01/02. Original
[ADR-P2-010](../architecture/ADR-P2-010_CONTROLLED_EVENT_PROJECTION.md).
No new dependency, licence, broker, background task, public HTTP route or later
phase is introduced. Preserved contracts and001..008 migrations are unchanged.

## Controlled interfaces

The offline operator's private QASCP_OPERATOR_FILE gains projection-authorize
with admin_dsn and projection_authorization containing tenant, connector,
active and expected_version. Version0 creates one source-scoped SQL-workload
grant; later changes compare the current version. Actual workload audit commits
atomically. No user permission is added and a connector source cannot be rebound.

Installed `qascp-project-event` (or `python -I -m qascp.event_projector`) reads
the bounded private QASCP_PROJECTOR_FILE, exactly tenant_dsn and command.
Command contains exactly tenant_id, event_id and explicitly declared finite
confidence0..1. On POSIX require0600; symlinks and files over65536 bytes fail.
DSNs require the existing TLS verification profile. No credentials/exception
payload are printed. A failure exits nonzero with a generic restricted-channel
message; success prints QASCP_PROJECTION_RECEIPT and an actual
[consumer-receipt2.0](../../contracts/qascp-2/graph/consumer-receipt-v2.schema.json).
The actual tenant SQL login must pass the existing HTTP-pool restricted-role
admission (no superuser/BYPASSRLS/role-creation/database-creation/replication, role
membership or owned relations); current_user and bound_tenant must match before
tenant data access. The login shares the documented trusted application SQL
boundary; this is not a separately isolated process identity or OIDC worker.

Every attempt revalidates connector membership/registration, source and explicit
workload grant under locks before reading the event. Complete immutable
resolution, resource ownership and actual outbox notification are required.
Only event-to-asset observed_on is emitted. Identity references are retained
context, not fabricated edges. No asset, future time or more than six source
fraction digits causes an explicit hold/error without a receipt or checkpoint.
Original timestamp/evidence stay unchanged; evidence is unavailable. Confidence
is declared, not measured. Source correction/reconciliation remains unimplemented.

T3 commits typed projection edges, one processed receipt, shared tenant graph
generation/monotonic position and actual workload audit together. Receipt event_id
names the outbox notification, while command event_id names the canonical event.
Logical consumer qascp.controlled-observed-on, version0.1, purpose event-observed-on
and input_version event-materialization:0.1 are fixed. Equivalent retries append
duplicate receipts pointing to the processed receipt and do not advance position.
Different confidence conflicts. An ambiguous commit response requires retrying
the exact command; no transport acknowledgment is treated as completion.

## Graph reads and compatibility

The existing graph0.2 endpoint now serves projected event nodes/observed_on
edges through the same bounded traversal and persisted cursor/snapshot engine.
Event visibility requires current graph:read plus inventory:write human
membership, active canonical source and source read/write ACL, explicit human
namespace grant and current connector/projector authority. These versions enter
the policy digest before nodes/edges/counts/expansion. Revocation hides the event
or restarts its cursor. Hidden events cannot connect visible assets.

The first-page graph-state lock precedes node/edge collection. Later committed
projections do not enter an older snapshot; current policy is still rechecked.
Existing snapshot encoding remains readable; the expanded policy digest may
require restarting a pre-upgrade cursor. Inventory and event0.1 receipts retain
their capture semantics and pending projection field. Graph global lag/completeness
remains unknown; a processed receipt proves only its specific association effect.

## Real-component matrix

| Case | Required behavior |
|---|---|
| EP01 | Actual workload audit, outbox-bound processed receipt, one position advance, graph0.2 observed_on and no forged manual claim. |
| EP02 | Three concurrent retries: one processed effect, two duplicate receipts; changed confidence cannot change position. |
| EP03 | Absent/revoked grant denies effect and current graph; restored authority allows duplicate replay. |
| EP04 | Revoked connector membership/registration or source blocks payload/effect and graph visibility. |
| EP05 | Required audit/edge failure rolls back checkpoint, effects and receipts; actual retry succeeds. |
| EP06 | Human namespace/source write revocation hides event and associations before graph expansion. |
| EP07 | Two tenants, wrong SQL binding/selectors, RLS, cross-tenant FK, immutable runtime storage, unreadable grants and metadata denial. |
| EP08 | Installed private-file CLI yields actual receipt; nonprivate file fails without credential output. |
| EP09 | Populated008 upgrade preserves membership, event/domain/outbox/audits/history and performs no backfill; first authorized projection works. |
| EP10 | Bounded cursor pages remain at prior snapshot despite later projection; revocation denies/restarts continuation. |
| EP11 | Incomplete persisted edge set fails closed in graph and projector replay; restored actual edge recovers. |
| EP12 | Actual blocked SQL audit holds workload grant until commit; concurrent revoke completes afterward and next attempt denies. |
| EP13 | Nanosecond source timestamp, future source time and identity-only event remain unprojected without receipt/position changes. |
| EP14 | Actual deferred processed-receipt-without-effects commit is rejected by database integrity. |

Five added unit cases cover strict command/precision, typed event endpoints,
snapshot roundtrip and hidden-event traversal. Fourteen integration cases use
real disposable PostgreSQL, installed CLI and authenticated HTTPS/OIDC graph
entry points. Fixtures are outside runtime; no fake processed receipts or
authorization/database mocks replace execution. The incomplete-receipt negative
probe must roll back and is explicitly test-only. Older-migration resource
selection supplies the actual immutable SQL only.

## Verification state

Supported Linux x86_64 / CPython3.14 checks remain mandatory: foundation,
full offline OpenAPI validation, cumulative unit and real integration suites,
hash-locked dependencies, two identical wheel builds, installed-artifact checks,
reviewed image build, bounded Python/image scans, evidence upload and required
QASCP Foundation Gate. No pins, assertions, timeouts or gates are relaxed.
Exact-source run, counts, wheel/image hashes and scans will be bound in the PR
after execution. Current source documentation is an authoring-time snapshot,
not a self-approval or claim that pending checks ran.

[Native Windows preparation](evidence/projection-local-2026-12-06.json) records
actual commands/environment/results, including missing validators/dependencies
and symlink limitations. Supported execution is separate. New source requires
fresh cumulative evidence. Older successful runs retain their original scope.

First candidate5c1862c in [run47688126013](https://github.com/ManeaAlShabrain/QASCP/actions/runs/47688126013)
passed182 foundation tests but integration129 had one failure/one error; the
gate failed and scans did not run. Actual pre009 manual producer compatibility
was broken by the new scope lookup; coherent absent009 capability now retains
the old manual path and its policy digest, while inconsistent new storage fails
closed. The corruption-test restore used an unbound DBA connection, correctly
rejected by deferred FORCE-RLS checks and emitting a connection warning. Restore
now uses the authenticated tenant role and explicit exceptional cleanup; no
constraint was relaxed. CLI grant/console and depth2 continuation checks were
also strengthened. A new full supported run is required after these changes.

Separate current-source security/architecture, substantive bilingual/source,
requirements and verification reviews plus owner package/phase decisions remain
required. MGRAPH-001/INTAKE-001 retain their separate re-review states.
Full BANK-01 and command-center acceptance, source corrections/rebinding,
generation rebuild/reconciliation, retention, P3 broker resilience and human
enterprise/production/regulatory/rights decisions remain outside this candidate.

## ملخص عربي

أُضيف مسار تشغيل مضبوط لإسقاط الحدث على الرسم البياني بعلاقة observed_on مع
الأصول المرتبطة به. يتحقق النظام من هوية اتصال قاعدة البيانات وصلاحيات الموصل
والمصدر قبل القراءة، ويحفظ العلاقات وإيصال المعالجة والتدقيق وموضع المعالجة
معًا. إعادة المحاولة لا تكرر الأثر، وسحب الصلاحيات يمنع التشغيل أو عرض الحدث.
لا تمر العلاقات عبر حدث مخفي. الثقة معلنة وليست قياسًا، والدليل الأصلي غير
متحقق منه. هذا لا يعتمد اكتمال BANK-01 أو خروج P2 ولا يبدأ P3.

Final preparation review also aligned every fresh projector connection with the
existing configure_connection restricted-role check, rather than checking only
login/current_user/tenant binding. EP07 now verifies a temporarily unsafe
CREATEDB synthetic role is rejected before receipt/effect access and restores
NOCREATEDB afterward. This admission hardening requires another fresh complete
source-bound run; earlier runs retain their own scope.
