# BANK-01 connected core and controlled T3 recovery verification

Proposed internal P2 verification candidate2026-12-06. Base merged
[PR59](https://github.com/ManeaAlShabrain/QASCP/pull/59) at
d973abb511bc403a08f409225e10ed9791d196c6. Prior source5ea68b7 passed311
tests/gate in run47689138853. Merge and successful checks do not accept a package
or close P2. The original phase/review history remains unchanged.

Scope: V2-P2-03/04/05, PRD-01/02/08/10, GOV-001..004, SEC-001..005,
ENG-001..003, P2-V01/02. Original
[ADR-P2-011](../architecture/ADR-P2-011_BANK01_CORE_VERIFICATION.md) and
[planned BANK-01 matrix](../architecture/QASCP_2_BANK01_BLUEPRINT.md).

## Fixture and actual entry points

BANK01-P2-CORE.1 creates two isolated synthetic tenants with identical display
aliases, source-record IDs and source-event keys. Each has an application asset,
database asset and service identity. Explicit MFA-human manual claims state
runs_as and accesses/entitlement. A registered connector submits a raw-octet
observation referencing all three, followed by complete human resolution,
canonical event materialization and the actual installed projector console CLI.
Read the graph0.2 endpoint from the application at depth2: exactly four authorized
nodes and four edges connect those declared facts. No display-name merging,
finding/case, compromise conclusion, observed-use inference or risk calibration
is manufactured. Confidence is explicitly declared; original evidence remains
unavailable and global graph completeness/lag remains unknown.

All operations use the installed, unchanged0.9.0 wheel, TLS PostgreSQL, real
signed OIDC credentials and HTTPS service. Fixtures and fault controls live only
in integration_tests. There is no runtime synthetic fallback or fault switch.
Schema/migration files001..009, runtime source, contracts, package version,
dependency pins and reviewed image inputs stay byte-identical.

## Required assertion groups

| Group | Actual connected evidence | Planned matrix coverage and limits |
|---|---|---|
| BK01 | Two-tenant full chain; exact graph; original HTTP-octet SHA256 links intake, human resolution, canonical event/outbox, processed receipt/position and actual connector/user/workload audits. | BA01 core under current manual profiles, BA02 name/key separation. Versioned connector import families are not claimed. |
| BK02 | Foreign tenant/root/intake/claim endpoint/resolution attempts deny without changing the connected scenario. | BA02 connected-path probes; component RLS/FK/role regressions remain mandatory. |
| BK03 | Four concurrent installed CLI attempts across two tenants yield one processed effect and one duplicate each; exact intake replay and eight interleaved shared-client graph reads stay scoped. | BA03/04 controlled-path evidence, not broker/worker fairness or ordering certification. |
| BK04 | Observe the actual uncommitted SQL audit pause, kill only the test's own projector client process, verify backend disappearance and complete rollback, then retry once and replay duplicate. | BA05 controlled T3 precommit client-process crash; not T1/T2 process, host or database crash coverage. |
| BK05 | Close the real stdout read pipe: installed CLI cannot deliver acknowledgment after commit; one processed result persists and retry links a duplicate without another graph-position advance. | BA05 T3 postcommit acknowledgment loss, not a claim of generic remote transport recovery. |
| BK06 | Human namespace and SQL-workload revocation hide event-derived facts or deny execution; restoring one authority cannot override the other; restoring both preserves original lineage. | BA06/07 bounded connected-path revocation and hidden-event filtering. |

Temporary test SQL pause triggers are removed and child processes/pipes are
closed even after failure. Runtime statement/lock/deadline bounds are unchanged.
No commit, authorization, database effect or receipt is mocked. Killing the
specific spawned test client does not stop the database or service and makes
no production mutation.

## Evidence binding and required commands

The test class writes `.p2-bank01-evidence.json` from completed assertion groups
with actual source revision, installed version, wheel hash, safe synthetic trace
IDs and explicit gaps. Missing/uncompleted cases remain explicit. The report
cannot turn a failed unittest run/cleanup or missing review into a success.

The additive CI step runs
`.venv-p2/bin/python scripts/verify_bank01_evidence.py` after successful full
integration. It requires all six groups, the actual GITHUB_SHA, supported
Linux x86_64/CPython3.14 profile and unchanged tested0.9.0 wheel SHA256
`8db7ac4568edf10ebb8041fb92a5a16b8695f4687e18006981c8405ec998b29b`.
The report SHA256 is printed and the real file is uploaded alongside wheel,
SBOMs and scan reports. Existing hash-locked installation, full offline OpenAPI,
foundation/unit/integration, reproducible wheel, installed-artifact, image,
bounded scans and required gate remain mandatory and unchanged.

[Native preparation](evidence/bank01-local-2026-12-06.json) records actual Windows
commands/environment/outcomes, including any missing dependencies/symlink
limitations. A missing native database report is not supported execution.
Source-bound Linux results and report/artifact hashes will be recorded in the PR
after execution. Pending statements here are authoring-time snapshots, not
self-approval or a claim that unexecuted checks passed.

## Remaining acceptance boundaries

This candidate verifies a core scenario, not every BA01..BA11 criterion.
T1/T2 process-crash paths, connector import/correction/version/withdrawal
families (BA08), generation rebuild/source-checkpoint reconciliation (BA09),
bilingual command-center/accessibility views (BA11), retention and full BANK-01
acceptance remain pending. Existing regression evidence retains its own scope;
it does not silently satisfy these gaps. P3 broker resilience and later phases
are not started.

Current-source separate security/architecture, substantive bilingual/source,
requirements and verification reviews plus owner package/phase decisions remain
required. MGRAPH-001/INTAKE-001 retain separate re-review states. No independent
reviewer identity, P2 exit, customer/enterprise/production, regulatory or rights
acceptance is recorded by this implementing session.

## ملخص عربي

يجمع الاختبار أصولًا وهوية وعلاقات معلنة وحدثًا واردًا وربطه وإسقاطه على الرسم
البياني، مع تتبّع سجلات التدقيق الفعلية لمستأجرين منفصلين. ويختبر توقف عملية
الإسقاط قبل الحفظ، وفقدان تأكيد النجاح بعد الحفظ، ثم إعادة المحاولة دون تكرار
الأثر. التقرير مرتبط ببصمة الحزمة والنسخة المختبرة، ويذكر الفجوات صراحة.
هذا تحقق لمسار أساسي اصطناعي، وليس اعتمادًا كاملًا لـBANK-01 أو خروج P2.
