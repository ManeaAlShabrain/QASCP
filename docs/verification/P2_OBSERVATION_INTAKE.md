# P2 registered connector observation intake

Candidate0.6.0; P2 pending review, synthetic internal development only.
Base merged55/dd2671d35a020edbf938295c1d72a9160274e470; previous source37e11f1
passed236 tests and its required gate in
[run46716061813](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46716061813).
Those results retain their earlier scope. Current exact-source verification,
tested merge/tree, wheel digest and scan results must be bound in this PR's
subsequent verification packet; they are pending at authoring.

[ADR-P2-007](../architecture/ADR-P2-007_CONNECTOR_INTAKE.md) records original
design before implementation. Scope: V2-P2-04, PRD-02/08/10,
GOV-001..004, SEC-001..005, ENG-001..003, P2-V01/02. Application dependency
pins, frozen contracts, CI checks and accepted migrations remain unchanged.
The existing base-image BusyBox security revision is recorded below; no new
dependency or license family is introduced.

## Implemented boundary

POST /api/v2/observations implements the selected OpenAPI0.2 intake and
Receipt/Error shapes, using external-observation1.0. The common OIDC verifier
retains signed issuer/audience/key/header/time checks and bounded discovery.
A separate connector verification method permits non-MFA service tokens only
at the intake route; current active connector membership and registration,
not caller role claims, establish authority. Every existing human route
continues to require MFA. Tokens expired before access or at the final audit
boundary fail closed. Registration/member locks serialize actual revocation.

The private-file connector-register command creates an explicit connector
principal and one immutable tenant/connector/actor binding, or changes the
active flag under an expected version. It does not promote users, rebind an
existing identity, restore revoked membership permissions or reactivate a
disabled member. A required actual database workload audit commits atomically.
Fresh and upgraded runtime roles receive matching restricted SQL grants.

The T1 transaction retains exact raw entity bytes/digest, an original
normalized-observation1.0 envelope with trusted-context1.0, the connector's
acceptance audit, and outbox-event1.0 plus actual workload enqueue audit. The
request has no authority to supply context, replay digest or verified status.
Only100 retained observations per connector are allowed in this bounded
synthetic profile. New work at capacity returns429; replays still reauthorize
and return their prior IDs/arrival/digest without duplicate acceptance/events.
A separate replay-access audit records the current actor and authority.
This cap is an engineering bound, not an approved availability/retention SLO.

Valid Unicode scalar keys are compared by exact UTF-8 bytes without case or
Unicode normalization; NUL is representable. Escaped normalized JSON TEXT
avoids PostgreSQL JSONB's NUL limitation. RFC3339 precision and offsets are
retained; UUID spelling is canonicalized only after raw-body hashing. Intake
supports bounded identity-encoded content and decoded HTTP chunked transfer;
other content encodings are rejected. Raw bodies are capped at1MiB and a3s
receive budget. No caller reference is fetched. Original-evidence claims stay
unavailable in this no-retriever profile; absent claims stay not_claimed.

Resource/correction source IDs remain unresolved within their connector
namespace. The receipt's persisted state is pending; no graph projection,
source completeness, finding, case or evidence verification is invented.

## Actual entry-point tests

Six pure parser tests cover field authority, valid references, exact Unicode,
UUID normalization, retained timestamp precision/offsets, invalid instants,
resource uniqueness/bounds and evidence-claim syntax. Fifteen installed
HTTPS/OIDC/TLS PostgreSQL tests cover:

| Case | Required evidence |
| --- | --- |
| 01 | Schema-valid normalized context, raw bytes/digest, actual connector audit and database workload outbox/audit. |
| 02 | Concurrent identical requests yield201/200 and one event/acceptance; replay preserves identifiers and changed octets409. |
| 03 | Same connector/key in two tenants remains separate; wrong selector/registration and forged token roles fail; unknown membership has no fabricated audit. |
| 04 | Non-MFA connector tokens fail human routes; invalid signature and already-expired tokens fail authentication. |
| 05 | Current registration/member revocation denies old-byte replay; explicit registration reactivation reauthorizes without altering the original observation. |
| 06 | Actual escaped NUL/resource values, precision and chunked replay; evidence references retained without verified status. |
| 07 | Caller authority fields, duplicate JSON members, invalid UTF-8, oversized body, unsupported encoding and query selectors fail. |
| 08 | Event/connector-audit/workload-audit failure or disabled capture rolls back observation/outbox/audit together. |
| 09 | Real private-file CLI registration, stale version/identity rebinding denial and failed operator audit rollback. |
| 10 |100 actual HTTPS observations reach the bound; original replay/conflict semantics survive at capacity; new work429. |
| 11 | Raw table/view RLS, forged tenant GUC, cross-tenant FK and runtime/metadata privilege denials. |
| 12 | Nonempty005 upgrade retains real manual facts/outbox/audits/memberships/history; creates no external observations; subsequent actual connector intake works. |
| 13 | Actual SQL wait observations show revocation blocked by the in-flight authorized transaction; first commit succeeds, subsequent replay is denied. |
| 14 | A test-only late-audit pause crosses token expiry; a nontransactional sequence proves the pause was reached; the actual response401 and database show complete rollback. |
| 15 | Duplicate legacy connector issuer/subject across tenants blocks006 with unchanged memberships/migration history and no partial new schema. Case09 additionally rejects a second-tenant registration of a current connector identity. |

All earlier P1, tenant, inventory, graph, snapshot, codec, cursor, manual HTTP,
outbox and real migration checks remain cumulative. Run the unchanged supported
Linux x86_64/CPython3.14 hash-locked pipeline, full validators, installed wheel,
two-build byte comparison, real services/database, bounded scans and mandatory
gate. Keep actual local failures, unsupported environments and preceding failed
CI explicit. Current results belong to the exact tested revision, not this
authoring-time pending marker.

## Remaining work

At source80a9fa4d07bd51b1d10bedfcb26661c7b695d470,
[run46726989585](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46726989585)
passed168 foundation and89 actual integration tests and the required gate.
Its image scan nevertheless reported CVE-2026-140044, severity UNKNOWN, for
busybox/busybox-binsh/ssl_client1.37.0-r31, with Alpine fixed version1.37.0-r32.
The image report digest is
ae35a586182621dfd0a7c8c97e703d8e388cbde792592df7c212aba1f9edf696.
Passing the High/Critical gate does not erase unrated findings or supply risk
acceptance. Existing download-only discovery is extended to these existing
base-image packages to obtain actual official hashes before freezing an update.
No severity suppression or threshold change is made. Source/retrieval, license
metadata and fresh exact-source tests/scans remain required.

Actual [discovery46728058002](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46728058002)
at sourceb402c5d6bb52e67b7c68aa3595fbaf5df0ca8630 returned official
busybox/busybox-binsh/ssl_client1.37.0-r32 and their exact hashes. The
[image input receipt](p2-image-patch-receipt.json) freezes those values. The
official Alpine APKBUILD was read and agrees on the release, GPL-2.0-only
declaration and listed secfix; the [original usage/source notice](../../ci/notices/BusyBox.NOTICE)
keeps rights/redistribution decisions separate. Existing OpenSSL/libxml2/su-exec
hashes and base image remain unchanged. Filename validation now also permits
the underscore in the official ssl_client basename while retaining the fixed
origin, basename-only restriction and exact hash verification. No gate or
severity threshold is weakened. Final source/image tests and scans remain
pending at this freeze's authoring time.

Implementation inspection correction after initial candidate098cb5f:
that candidate hashed the original, unchanged bytes inside the domain service
after request parsing. The revised adapter computes the authoritative digest
immediately after receiving entity bytes, before JSON decoding/validation, and
the domain independently checks that digest against the retained bytes. This
matches the specified ordering without trusting a caller digest or changing
any wire contract. Earlier CI outcomes retain their own source; fresh exact
checks are mandatory for the corrected source.

INTAKE-001, implementer inspection, READY FOR SEPARATE RE-REVIEW: initial
registration uniqueness was tenant-local, allowing an administrator to reuse
one signed connector identity across tenants contrary to the selected one-tenant
binding. Migration006 now enforces global connector issuer/subject uniqueness
without restricting human multi-tenant memberships. New positive/negative
registration and failed-upgrade assertions cover that invariant. No real
cross-tenant exploit or separate reviewer closure is claimed. Current exact
tests must pass and the required separate reviewer must verify the disposition.

Delivery leases/acks and current worker authorization, consumer projection and
receipts, canonical source resolution, correction/retraction semantics,
retention/reconciliation and BANK-01 remain pending. Broker resilience is P3.
P2 is not phase-approved. Four actual separate AI review conversations and
owner package acceptance are still required; this implementer has not supplied
those reviews. MGRAPH-001 retains its existing separate re-review state.
Later qualified independent human/customer/production/regulatory gates remain.

## ملخص النطاق

تستقبل الخدمة الملاحظات من موصل مسجّل ذي صلاحية فعلية ضمن المؤسسة المحددة.
تحفظ الطلب الأصلي وبصمته والسياق الموثوق والتدقيق وحدث Outbox ضمن معاملة
واحدة. لا تمنح بيانات الطلب صلاحيات، ولا تُنشأ علاقات أو أدلة متحققة تلقائيًا؛
تبقى الملاحظة معلّقة حتى تنفيذ الربط المستقل. تظل متطلبات MFA لمسارات
المستخدمين قائمة، وتُرفض إعادة الطلب بعد سحب صلاحية الموصل. قبول الحزمة
وخروج P2 وخطوات الاستخدام الفعلي ما زالت بحاجة إلى المراجعات والاعتماد.
