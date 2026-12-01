# P2 authorized manual observation resolution

Candidate0.7.0 / P2 pending review / internal synthetic development only.
Base merged56/e1d8c20e5e9eb5e5997886aae5b6d50f0105d8d3. Previous sourcec379c30
passed257 tests/gate in [run46729010414](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46729010414).
Those results retain their prior scope. Current exact-source CI, tested
merge/tree, wheel and bounded scan outcomes must be bound in this candidate's
PR packet after execution; they are pending at authoring.

[ADR-P2-008](../architecture/ADR-P2-008_OBSERVATION_RESOLUTION.md) records original
design before code. Scope: V2-P2-04/05 source-resolution prerequisite,
PRD-01/02/08/10, GOV-001..004, SEC-001..005, ENG-001..003, P2-V01/02.
New [resolution OpenAPI0.1](../../contracts/p2/resolution-openapi-0.1.json) is a
separate interface; frozen contracts, earlier migrations001..006 and dependency
pins remain unchanged. CI adds validation of this document with the existing
full offline validator and shared static policy; no checks are removed.

## Supported workflow

The private-file resolution-authorize command explicitly grants a human actor
access to a connector namespace and binds it to one existing inventory source.
This immutable source assignment and expected-version namespace grants have a
required atomic actual database workload audit. No membership permissions are
automatically granted. The actor must independently have current inventory:write
and read+write ACL access to that source. Registration/account/source/namespace
revocation is rechecked at every operation.

POST and GET /api/v2/observations/{observation_id}/resolution use the existing
MFA human identity profile. A definer lock helper follows the role-bound/FORCE
RLS model and releases no envelope until current membership, connector status,
namespace grant and source ACL checks succeed. Source and resource locks remain
through audit/commit. Missing/invisible observations/resources return the same
404; missing resolution or incomplete reference coverage returns409. No raw
observation payload, hidden subset or count is returned.

The declared bindings must cover the observation's exact (kind, source_id) set.
Only existing same-tenant asset/identity records in the assigned source are
eligible; finding/AI references remain unresolved. Exact scalar Unicode/NUL
source keys are stored as UTF-8 BYTEA. Commands are canonicalized by typed
binding order and hashed for logical replay: new201, equivalent200, altered
binding409. One READ COMMITTED namespace-serialized transaction commits maps,
header, all links and human audit. Namespace keys cannot be rebound. Composite
FKs enforce source, kind, resource, observation and tenant provenance; required
audit or link failure rolls back all effects. Runtime domain rows are immutable
and audit privileges are INSERT-only. Private SQL credentials/application/DBA
retain the earlier trusted boundary.

Responses label the result authorized_manual_mapping. This is an explicit
attributable declaration, not proof that an external identity is verified.
The original intake remains pending; no event/graph projection, consumer
processed receipt, source completeness, confidence score or finding is invented.
The new POST is bounded to512KiB/100 references with a3s receive budget.
Original observation intake and its raw-octet replay rules remain unchanged.

## Verification matrix

Six pure parser tests cover logical ordering/digests, exact Unicode/NUL, duplicate
keys,100-reference bounds, caller authority fields, kinds and canonical IDs.
Fourteen installed real HTTPS/OIDC/TLS PostgreSQL tests cover:

| Case | Evidence |
| --- | --- |
| 01 | Actual explicit mappings, schema-valid current read, truthful human audit, original pending state and zero invented graph claims. |
| 02 | Concurrent identical declarations yield201/200 and one resolution; order-insensitive replay and changed-target conflict. |
| 03 | Partial, unknown, wrong-kind and unsupported source references fail without partial maps/header/links. |
| 04 | Namespace grant and source ACL are independent; current source/namespace revocation denies read and replay without identifiers. |
| 05 | Source, connector-registration and connector-membership revocation is rechecked after a stored resolution. |
| 06 | Immutable namespace source; same display names in other sources cannot merge or authorize resources. |
| 07 | Namespace key reuse across observations preserves one mapping; rebinding conflicts atomically. |
| 08 | Two actual tenants, role-bound RLS/forged selector, same-tenant FK, runtime and metadata role denials. |
| 09 | Failed human audit, partial link insert or operator audit rolls back all associated domain/ACL/scope effects. |
| 10 | Actual private-file CLI, unchanged MFA, query/body authority rejection, exact NUL/Unicode HTTP round trip. |
| 11 | Actual SQL wait observations prove source ACL revocation waits for the in-flight authorized read; later access404. |
| 12 | Nonempty006 upgrade preserves actual intake, outbox, audit, inventory, memberships and migration hashes; new resolution succeeds. |
| 13 | Actual complete100-reference declaration and current read, with explicit human alias choices. |
| 14 | A real resource-row blocker parks POST after authority locks; namespace revocation must wait on its ACL row before advisory serialization. Releasing the resource lock permits201 then revocation, preventing the lock-order inversion. |

All earlier tests remain cumulative. Required supported recipe stays Linux
x86_64/CPython3.14 with existing hash-locked wheels/full validators, two matching
builds, installed artifact, real services/database, bounded scans and required
gate. Local Windows limitations and failed preparation checks must be explicit;
they are not execution proof for the supported artifact. The initial pure parser
attempt exposed an unnecessary import of dependency-bearing config; using the
stdlib UUID validator removed that coupling, and subsequent six parser checks
passed. Actual final candidate evidence belongs in the source-bound PR packet.

## Remaining scope and decisions

Cross-source reconciliation, rebind/correction workflows, dispatcher leases/acks,
current worker authorization, actual event/graph projection and consumer receipts,
retention/reconciliation and complete BANK-01 remain pending. No P3 broker work
is started. Separate current-source AI reviews and owner package/phase acceptance
remain required; this implementer has not supplied those reviews. MGRAPH-001 and
INTAKE-001 retain their previous separate re-review states. Customer/production,
qualified independent human and regulatory/rights gates remain unapproved.

## ملخص النطاق

يربط مستخدم مخوّل مراجع الملاحظة يدويًا بموارد موجودة ضمن مصدر الجرد المصرّح
به. تُراجع صلاحيات المستخدم والموصل والمصدر عند كل قراءة أو إعادة طلب، ويُلغى
التغيير كله إذا فشل التدقيق أو تعذر ربط أي مرجع. لا يُستنتج التطابق من الأسماء،
ولا تنشأ موارد أو علاقات أو أدلة متحققة تلقائيًا. تبقى الملاحظة معلّقة حتى تنفيذ
المعالجة الفعلية، وتبقى مراجعات الحزمة واعتمادها وخروج P2 قرارات منفصلة.
