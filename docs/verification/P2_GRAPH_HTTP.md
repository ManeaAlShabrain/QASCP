# P2 authorized manual graph HTTPS candidate

2026-12-01. V2-P2-03, Internal Development Readiness implementation candidate.
Base: merged PR53 at6bad9e076e8462ed7557a3719654e7d04b13fd49 (same9839f319...
tree as its tested source). No package or P2 exit approval is recorded.

Requirements: PRD-01/06/08/10; GOV-001..004; SEC-001..005; ENG-001..003; P2-V01/02.
[Design](../architecture/ADR-P2-005_MANUAL_GRAPH_API.md).
[Preparation/recovery status](evidence/graph-http-local-2026-12-01.json).
That preparation record is historical, not proof of a passing reconstructed
candidate. Exact candidate CI/artifact/current-review references belong in its PR.

## Interfaces and boundaries

- POST /api/v2/graph/manual-claims: original separate
  [manual0.1 contract](../../contracts/p2/manual-graph-openapi-0.1.json).
  Strict16KiB unique-member JSON carries explicit relation/qualifier/confidence,
  endpoint UUIDs, exact source key and UTC validity. Current OIDC human graph:write
  and source write/read plus endpoint read access are rechecked before every
  assertion/replay. Original octets/digest, actor, observation, typed claim, graph
  position and audit commit atomically. Same bytes replay original IDs; different
  bytes conflict. Evidence kind is manual_declaration; original status not_claimed.
- GET /api/v2/graph/nodes/{node_id}/neighbors: selected graph0.2 current-only
  profile. Page AND error shapes match frozen contracts. Each page rechecks
  membership graph:read, source ACL and real resource/observation provenance.
  Root absent/invisible uses404; historical selectors400. With zero visible
  claims an authorized existing root returns200 with only that root and unknown
  projection state, independently of hidden facts or previous initialization.
  Projection state stays unknown, without an external-source completeness claim.
- Offline scripts/p2_operator.py graph-authorize reads private0600
  QASCP_OPERATOR_FILE: admin_dsn plus graph_authorization containing tenant,
  actor and optional Boolean write. It adds graph:read and optionally graph:write
  to an existing active human, atomically audits the actual database workload and
  rolls back permissions on audit failure. This is additive, not a revoke command;
  source ACL remains independently necessary. No automatic promotion.

Package candidate0.4.0 adds migration004. Original001..003 bytes and frozen
contracts are preserved. The existing schema002 upgrade test compares the exact
installed migration set. New/existing tenant roles receive matching grants.
Runtime cannot update/delete original manual observations/claims, read or mutate
audit, or arbitrarily change a projection generation/position. DB FKs bind
same-tenant typed endpoints, provenance and original observation/audit. SQL
credentials/application/DBA remain trusted; stolen private tenant credentials
can fabricate same-tenant data/audit, as previously documented.

The snapshot policy stamp hashes actual member and visible source/ACL revisions.
Locks precede data expansion and bounds. Readers freeze committed projection
position while materializing. Appending claims preserves old pages; source,
membership and inventory changes invalidate retained snapshots. Continuation
rechecks current DB data. Opaque cursor UUID is only an untrusted selector;
inner HMAC authenticates before JSON parse and binds actual trusted state.
Keys remain process-local: one-worker internal profile. Shared-worker key
distribution remains pending. Existing depth/page/node/edge/TTL/quota/compute
bounds and five-second total DB operation budget remain. Complete initial pages
need no retained continuation; truncated pages do. An authorized cold read
initializes only a zero graph position and stable server-random generation.
The deferred audit FK records the actual human read responsible for that
metadata creation. Original observations and claims remain exclusive to real
authorized assertions; the fresh-DB test verifies their tables are empty after
zero initialization. Subsequent reads do not update this position/audit link.
Audit failure or unknown commit never emits success or a partially complete result.

This is a manual producer/reader slice, not connector intake/import, correction/
retraction, outbox, BANK-01 completion, enterprise acceptance or production access.
Those later package/review requirements remain pending; no P3 starts.

## Verification

Six original parser tests and all earlier core/cursor/lifecycle/codec tests,
full foundation/schema/OpenAPI checks and14 new installed HTTPS/PostgreSQL
tests: real producer/audit/pages; exact signed coverage; octet replay/conflict
and reauthorization; tenant keys/endpoints/cursors; hidden intermediaries and
provenance; tamper/query/actor/retired state; frozen append; audit rollback;
known-member/nonhuman denials; actual operator CLI; strict JSON/auth/history/body
guards; DB FKs/privileges; real graph policy locks versus concurrent ACL revocation;
nonempty schema003 upgrade preserving inventory/snapshot/permissions, followed by
cold-read hidden-fact noninterference for a read-only principal; concurrent
duplicate requests with exactly one fact/position advance.

CI adds offline validation of the new contract, without weakening a dependency,
job, security policy or required gate. Supported Linux installed wheel, real
HTTPS/OIDC/PostgreSQL, repeated builds, SBOM/scans and the required gate must pass
the exact reconstructed candidate. Local Windows tests before transport loss
cannot substitute for that evidence. Four separate current-source AI dispositions,
owner package acceptance and later independent human gates remain distinct.

## الحالة العربية

يضيف المرشح تسجيل العلاقات اليدوية وملاحظاتها وتدقيقها داخل المعاملة، وواجهة
تعيد التحقق من الصلاحيات والمصادر عند كل صفحة. لا تمنح بيانات الهوية الوصفية
صلاحيات دخول، ولا يعني التصريح اليدوي تحققًا من نظام خارجي. أُعيد بناء الملفات
بعد انقطاع البيئة؛ تعتمد نتيجة المرشح على اختبارات CI للنسخة المنشورة نفسها.
ما زال إدخال الموصلات وحزمة BANK-01 وقبول الحزمة وخروج P2 معلّقًا.
