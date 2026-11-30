# V2-P2-02 - Inventory, identity metadata and manual source bindings

2026-11-30. PRD-01/08/10; SEC-001..005; GOV-001..004; ENG-001..003;
P2-V01/02. [ADR-P2-002](../architecture/ADR-P2-002_INVENTORY_SOURCES.md).
Prerequisite [first-package acceptance](../governance/decisions/P2-PKG-01-ACCEPTANCE.md).
Implementation candidate only; current-source verification/review/owner acceptance
must be bound to the next PR. P2 phase exit remains pending.

## Delivered profile

Package0.2.0 adds a separately versioned [manual-inventory API0.1](../../contracts/p2/inventory-openapi-0.1.json).
Create/list/update a manual source; grant/revoke source access to an existing
same-tenant active human member; create/read/list/version-update an asset or
identity metadata record. Each mutation/access audit is committed before success.
Default deny uses current server membership and source ACL; token roles and
inventory identity metadata cannot grant application access.

Source owner and source/resource identities are immutable. Binding keys are
tenant/manual-source/exact source-record ID. Names and issuer/subject equality
never merge records across sources or tenants. Unknown criticality/status remain
unknown. Registry/domain/binding completeness and fixed kinds are deferred DB
invariants. Manual metadata is not connector evidence and creates no graph edge,
observation, CommandReceipt, outbox, risk finding or AI decision.

Identity issuer/subject and asset subtype changes require a later explicit
reassignment/correction workflow; this profile returns409. Mutable metadata
updates require expected_version; concurrency/stale updates conflict. Source
disable stops new writes while currently authorized metadata remains readable.
ACL revocation stops future access; membership revocation is always rechecked.
Inventory human/service records are separate from real login memberships.

Pages use exclusive UUID after positions, max50 and next_after, with current
authorization before selection and no totals/hidden-source counts. Pages are
best-effort live inventory pages, not graph snapshots or signed cursors. SQL
transactions have a5s overall budget and3s socket/connection waits, statement/
lock limits and reset/discard. HTTP JSON is max16384bytes, strict unique members,
fixed fields/types and3s body budget. Identifiers are canonical UUIDs or exact
bounded ASCII source keys. Strings must be NFC and free of control/format chars.

Create-resource retries cannot duplicate a stable source key;409 requires an
authorized fresh read. PUT retries must refresh after a version conflict. Source
creation is ordinary non-idempotent POST: do not blindly retry an ambiguous
transport failure or identify a source by name. An authorized operator can
reconcile its correlation ID against committed audit before a new decision.
Unknown commit outcomes do not prove rollback. No automatic production retry or
customer recovery acceptance is claimed.

Runtime SQL credentials remain private per-tenant service credentials. RLS
prevents changing tenant with a forged GUC. Stolen credentials/whole-process or
privileged DBA compromise can fabricate same-tenant actors/data/audit or expose
held credentials; source ACL is an application authorization boundary, not a
claim that compromised private SQL credentials are safe. Metadata-only definers
have no tenant grants. Runtime cannot own/bypass RLS, delete domain rows, mutate
bindings/types, or read/update/delete/truncate audit. Offline DBA/migrator remain
privileged trust roots. Retention, custody, field-level enterprise classification,
customer management and native-client/redistribution rights holds remain.

## Explicit permission and upgrade operations

No existing user is automatically promoted. An authorized offline operator may
run the installed environment's Python against `scripts/p2_operator.py inventory-authorize`.
The private0600QASCP_OPERATOR_FILE contains admin_dsn plus inventory_authorization
with canonical tenant and actor. It requires an existing active human member,
atomically grants inventory:read/write/admin and records the actual database
workload principal with event/correlation and target authorization version.
Audit failure rolls back permissions. No-op authorization still produces audit.
Secrets never enter command arguments, receipts or logs.

Use the existing supported Linux x86_64/CPython3.14, hash-locked wheels-only build,
strict TLS PostgreSQL test image and [foundation validation recipe](P2_TENANT_FOUNDATION.md).
Build/install0.2.0 wheel, run qascp-migrate with dedicated migration credentials,
then start qascp-serve with runtime-only credentials. Migration002 gives existing
roles the same required grants as new roles, leaves existing tenant/membership/
audit records intact and appends its own attributable migration event.001bytes
are preserved. Run migration before enabling new inventory operations.

The test harness can install EXACT packaged001 alone, provision existing tenants,
exercise original tenant HTTPS, then upgrade to002 and verify prior rows/version
audit links unchanged, no automatic inventory permissions, and successful
authorized inventory operation only after explicit audited grant. This is schema
upgrade evidence from the accepted preceding schema, not an enterprise rollback,
backup restore or customer deployment claim. Baseline fixture logic stays in
integration_tests outside the installed runtime.

```sh
.venv-contracts/bin/python scripts/verify_foundation.py
.venv-contracts/bin/python scripts/verify_openapi_contracts.py
.venv-contracts/bin/python -c 'from pathlib import Path; from scripts.verify_openapi_contracts import validate_document; print(validate_document(Path("contracts/p2/inventory-openapi-0.1.json").absolute()))'
.venv-contracts/bin/python -m unittest discover -s tests -v
.venv-p2/bin/python -m unittest discover -s integration_tests -v
```

Actual results remain pending until supported CI executes this exact candidate.
Windows local AST/foundation checks are not installed-application/DB evidence.
No new external dependency/source/regulatory text is adopted; original API/code/
tests and the existing reviewed pinned closure are used. Collect updated artifact
hashes/SBOM/scans and four separate fixed-source AI review dispositions. Keep all
earlier rejected reports and failed tests; only a separate reviewer verifies fixes.

## Preserved initial review and corrective work

Initialsource32769e135f8c352542abad53038bed946e596f06/tree3110cd2c3d0aac0cc5979da29f31dd20a9fa27bb
passed117foundation+39real integration tests and both bounded scans in
[run46332012666](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46332012666).
Separate security/final reviews nevertheless blocked acceptance: INV-SEC-01
identified known-member permission/inactive/nonhuman denials bypassing audit;
INV-FV-02/03 requested actual concurrent revocation and mutating-timeout evidence.
Passing tests did not override these findings or approve this package.

The correction records a known member's actual actor/type/authorization version,
skips domain work, commits a required denied audit and only then returns403.
Connector/system actor types are recorded truthfully when rejected; no human
identity is invented. Unknown membership remains default-denied separately.
Denied-audit storage failure returns503 rather than falsely reporting an audited
ordinary denial. Tests14..16 correlate actual HTTPS denials and audit, observe a
real PostgreSQL lock during concurrent ACL/source revocation, and verify every
new mutation rolls back when audit fails. The deadline test now performs a real
registry/domain/binding write before timing out and asserts all partial writes
and audit are absent afterward. These fixes are READY FOR RE-REVIEW, never
self-VERIFIED FIXED; updated supported execution/reviewer records remain required.

كشفت المراجعة نقصًا في تدقيق رفض صلاحيات العضو المعروف، رغم نجاح التشغيل
الأولي. يُسجّل التصحيح هوية المنفّذ ونوعه وإصداره الفعلي، ويمنع عمل المجال
ثم يلتزم بتدقيق الرفض قبل الرد. فشل التدقيق يمنع ادعاء رفض عادي موثّق.
وتختبر النسخة المصححة التعطيل المتزامن والتراجع عن كتابة فعلية عند انتهاء
المهلة؛ تظل النتيجة للمراجع المنفصل والاختبارات الفعلية، وليست اعتمادًا ذاتيًا.

## النطاق الحالي

الحزمة تضيف جردًا يدويًا ومصادر وصلاحيات على مستوى المصدر، مع معرّفات ثابتة
وتحديثات بإصدار متوقع وتدقيق ذري. لا تؤدي هوية الجرد إلى منح عضوية دخول، ولا
يُدمج سجلان لتشابه الاسم. يُوقف تعطيل المصدر الكتابة، ويمنع سحب الصلاحية
الوصول اللاحق. الصفحات محدودة وتُراجع صلاحياتها كل مرة، وليست لقطات للرسم
البياني. الترقية تحافظ على بيانات001 ولا تمنح صلاحيات الجرد تلقائيًا. الفحوص
والمراجعات والقبول تُوثّق على النسخة الفعلية؛ لا يُعلن نجاح قبل التنفيذ،
ولا يُمنح اعتماد P2 أو الإنتاج أو الاعتماد التنظيمي.
