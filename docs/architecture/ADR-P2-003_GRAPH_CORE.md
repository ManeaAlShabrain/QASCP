# ADR-P2-003 — Internal typed graph primitives

2026-12-01. Implementation candidate within V2-P2-03/#20, active P2.
Requirements PRD-01/06/10; GOV-001..004, SEC-001..005, ENG-001..003;
P2-V01/02. Refines accepted AD09/11/17 without changing frozen contracts.

## Choice and limits

Implement original standard-library-only traversal and HMAC cursor primitives
in the installed package before mounting an HTTP interface. Alternatives were
copying the static fixture oracle into runtime (rejected: unsigned fixture
markers and predeclared permissions are not security), or prematurely returning
empty graph pages without an evidence-backed writer (rejected: misleading).
These complete internal primitives are deliberately not imported by app.py.
No route, database writer, authorization service or fake observation is added.

The graph accepts immutable typed asset/identity nodes and owns, runs_as and
accesses claims. Types, qualifiers, canonical IDs, finite confidence, UTC times,
half-open intervals and endpoint closure are checked. Parallel attributable
claims remain separate; no confidence aggregation, display-name merge or
entitlement-to-compromise inference occurs. Each edge requires its observation
ID, whose real existence/access must be verified by the future trusted adapter.
The core alone cannot establish provenance or tenant isolation.

Traversal filters node, edge AND observation visibility before expansion;
depth1..2, incoming/outgoing/both, minimum-hop then edge-ID ordering, cycles
terminate. Each page has at most200edges/201nodes including root and all edge
endpoints. Dense traversal fails entirely after10000adjacency visits; accepted
input caps are10001nodes/50000claims. Limits are engineering bounds, not measured
SLOs or a guarantee every accepted input can complete. A reached compute budget
returns an error, never a complete-empty or partially complete result.

Snapshots freeze an adapter-assigned commit position, generation and selected
knowledge/valid instant. P2 accepts no differing historical selection. Projection
state stays unknown: no checkpoint producer exists in this slice. Snapshot
expiry is at most300seconds. Materialization/storage/max20snapshots per tenant,
deletion invalidation, transaction isolation and resource reauthorization are
still required adapter work; no open transaction is retained by the core.

Cursor keys use server-generated256bit entropy, HMAC-SHA256 and constant-time
MAC comparison before JSON parsing. Tokens bind current tenant/principal/policy
stamp, root/query, immutable snapshot/generation/commit/cutoff and expiry, plus
the final ordering key. Keys rotate on issuance after24hours, previous key
verification lasts at most300seconds; second rotation retires older keys early.
At most two keys exist. Revoke-all immediately retires every key. Process
restart invalidates all tokens. This process-local profile has no shared-worker
key distribution, external key lifecycle, operator endpoint or production
cryptographic approval. It must not be mistaken for deployed cursor service.

The authenticated internal JSON payload matches selected cursor-binding0.2
exactly, including UTC-Z timestamps, key_id and query_digest. The digest uses
UTF-8 sorted compact JSON of root_id/depth/limit/direction from typed Query;
producer and verifier share this one normalization. The immutable adapter
commit_position is additional MAC context, not an extra strict-schema field.
The token wire form is key_id.base64url(payload-without-padding).hex-HMAC.
Its MAC input is the UTF-8 wire prefix followed by dot and trusted commit_position.
The installed-wheel check validates BOTH page0.2 and cursor-binding0.2.
The initial4575179 candidate's nested internal binding shape was corrected after
separate verification identified its contract mismatch; its results keep their
original input. This correction introduces no contract version/identity change.

## Required integration before package acceptance

### Continuation: bounded local snapshot lifecycle (2026-12-01)

`graph_snapshots.Snapshots` now retains immutable typed snapshots within one
process. Admission and invalidation share a lock: at most20 active snapshots per
tenant across all principals,100 per process, and200000 node/edge/entry references
in total. The reference count is an engineering admission bound, not a measured
byte-memory limit. Capacity failure denies new admission; it never evicts another
active snapshot. Reusing a live tenant/snapshot identity fails without replacement.
Wall-clock expiry and a monotonic deadline prevent sliding expiry; a backwards
or invalid clock clears the store and fails the affected operation.

Lookup requires a newly derived scope matching tenant, principal and policy stamp.
Trusted invalidation hooks retire a tenant, a principal, or every whole snapshot
touching a node, edge or observation. Whole-snapshot invalidation preserves cursor
semantics instead of silently removing rows. These are internal adapter hooks:
the module neither authenticates callers nor subscribes to actual DB changes.
The future adapter must coordinate authorization, deletion and audit atomically,
and must never derive the current scope from cursor/public claims.

This follows the existing process-local cursor profile without adopting new
dependencies or contracts. Restart discards all snapshots. Multi-worker or
durable storage, deployment-wide quotas, automatic DB invalidation and atomic
audit remain undelivered. The alternative of labelling local locks as persistent
quota enforcement would misstate the boundary. A shared PostgreSQL-backed adapter
and its actual concurrent integration evidence remain required for acceptance.
Applicable requirements remain PRD-01/06/10, SEC-001..005, ENG-001..003 and
GOV-001..004; verification P2-V01/02. No earlier API, schema migration, handbook
policy or acceptance threshold is changed. Existing HTTP/inventory paths remain
unmodified. Unit tests and an extended installed-wheel test cover this slice;
local execution evidence is in the [lifecycle record](../verification/P2_GRAPH_SNAPSHOTS.md).

The trusted adapter must authenticate current membership and graph permission,
derive a policy stamp covering membership/source/resource/provenance changes,
apply real same-tenant DB/FK/RLS policy, validate observation references and
materialize a consistent authorized snapshot. Every continuation must revalidate
that authority BEFORE verifying and using its cursor. Never take visibility
sets, commit position, policy stamp or snapshot identity from public input.
The page core returns an internal final key; an HTTP adapter must authenticate
incoming cursors and add its issued next_cursor only for truncated pages.
It must validate the resulting response against adopted page0.2.

Remaining producer/intake, snapshot persistence/quota, API/DB authorization,
atomic audit, concurrency/revocation and real boundary tests remain blockers for
V2-P2-03 completion. No historical/P3 capabilities are enabled. No package or
phase acceptance is granted by this ADR.

Original design uses the owner's vision and accepted QASCP contracts/AD09–17.
No third-party code, new dependency, new regulatory applicability, external
content adoption or rights claim is introduced.

## القرار العربي

تطابق حمولة المؤشر الداخلية عقد cursor-binding0.2 المثبت، بأسماء الحقول
والأوقات بصيغة UTC-Z وبصمة الاستعلام. ترتبط نقطة تثبيت البيانات بالتوقيع
كسياق خادم إضافي دون تغيير حقول العقد. يتحقق اختبار الحزمة المثبتة من عقد
الصفحة وعقد المؤشر معًا. صُحح اختلاف شكل الحمولة الذي كشفته المراجعة في
النسخة4575179؛ وتبقى نتائج تلك النسخة محفوظة بنطاقها الأصلي.

تنفذ هذه الحزمة نواة داخلية أصلية للرسم البياني ومؤشرات متابعة محمية فقط؛
لا تضيف واجهة HTTP أو إثباتًا لمصدر الملاحظة أو عزلًا فعليًا جديدًا في قاعدة
البيانات. تُفحص صلاحية ظهور العقد والعلاقات والملاحظات قبل توسيع المسار.
حد الصفحة200علاقة و201عقدة، وعمق البحث خطوتان؛ تجاوز ميزانية الحساب يفشل
العملية كاملة. تُحفظ الادعاءات المتعارضة منفصلة، ولا يعني منح صلاحية أو
استخدامها وقوع اختراق. لا تتاح استعلامات تاريخية في P2.

تتطلب المتابعة تفويضًا حاليًا جديدًا ثم التحقق من توقيع المؤشر وربطه بهوية
المستخدم والمؤسسة والسياسة واللقطة والاستعلام. تنتهي اللقطة خلال300ثانية؛
تعيد إعادة تشغيل العملية أو إلغاء المفاتيح بدء الاستعلام. المفاتيح داخل
العملية فقط وليست خدمة مفاتيح إنتاجية. تبقى طبقة الربط وقاعدة البيانات
والحصص والتدقيق واختبارات التكامل شروطًا لإكمال الحزمة؛ لا يُعتمد خروج P2.
