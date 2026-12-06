# P2 canonical event materialization candidate

2026-12-06, internal synthetic development only. Base merged
[PR57](https://github.com/ManeaAlShabrain/QASCP/pull/57) at
b1cb8c657c854f4dcf366897676a71bfbff9292c; prior source856ec1d passed277
cumulative checks. Merge and verification are distinct from package/phase
acceptance. P2 remains active and unapproved for exit.

Scope: V2-P2-04/05 T2 domain prerequisite, PRD-01/02/08/10, GOV-001..004,
SEC-001..005, ENG-001..003, P2-V01/02. See the original
[ADR-P2-009](../architecture/ADR-P2-009_EVENT_MATERIALIZATION.md) and new
[event API0.1](../../contracts/p2/event-openapi-0.1.json).

## Interfaces and acceptance

POST `/api/v2/observations/{observation_id}/event` accepts exactly
`{"schema_version":"0.1","resolution_id":"<canonical UUID>"}`.
The MFA user needs active inventory:write membership, current connector
namespace authority and source read+write ACL. Connector membership/registration
and inventory source must remain active. Resolution_id must match the immutable
complete resolution. First creation201 and equivalent replay200 return one
stable event_id; GET uses exactly the same current authorization.

POST requires one Content-Length, identity encoding, application/json with
optional UTF-8 charset, at most4096 octets and three-second body collection.
No query parameters or caller-authored facts/authority are accepted. Resolution
creation remains a separate endpoint; a missing resolution or event returns409.
Malformed profile422, invalid transport400/413, invalid MFA401, global role403,
hidden/missing scope404, required storage/audit failure503. Error bodies expose
no partial canonical IDs or counts. The existing response wrapper remains
no-store and provides a new correlation ID per attempt.

Registry/domain/outbox and actual human/workload audit commit atomically. The
event refers to the exact original observation digest and existing immutable
resolution, preserving original source timestamp text and typed references.
Original evidence is unavailable; URLs are not fetched. Corrections409 remain
pending reconciliation. Both original intake and new event projection_state are
pending: there is no graph projection or processed consumer receipt.

Event records have no inventory source_binding, so existing asset/identity
inventory and manual graph interfaces cannot accidentally treat them as
identities or projected graph nodes. No old contract or migration is rewritten.
Migration008 preserves nonempty007 domain, audits, permissions and history and
does not backfill events. It grants existing and newly provisioned restricted
tenant roles the same new immutable storage permissions.

## Real-component verification matrix

| Case | Required evidence |
|---|---|
| EV01 | Installed HTTPS creation/read, event registry ownership, actual human and workload audit, valid outbox1.0, pending intake, no graph claim and unchanged inventory reads. |
| EV02 | Three concurrent commands create one event/outbox; stale resolution conflicts; a distinct observation at the same input version creates a distinct event. |
| EV03 | Unresolved, missing namespace and connector MFA denials reveal no domain data. |
| EV04 | Current connector membership/registration, source/ACL and global-role revocation apply to GET and replay. |
| EV05 | Required human audit, workload audit and disabled outbox trigger each prevent successful creation and roll back every new effect. |
| EV06 | Missing resolution links cause explicit failure, never partial success; restore actual links and re-read. |
| EV07 | Two tenants, forged SQL tenant GUC, cross-tenant FK references, immutable runtime privileges, unreadable audit and metadata-role denial. |
| EV08 | Deferred orphan-event and changed-version ownership checks reject incomplete event registries; valid prior event survives. |
| EV09 | Actual populated007 upgrade to008 preserves prior facts, audits, membership permissions and migration history; event works after upgrade and no-op migration. |
| EV10 | Exact NUL/Unicode keys, original timestamp precision/offset, unavailable original evidence and explicit correction hold. |
| EV11 | Caller fact/authority spoofing, query, oversized body, wrong media and duplicate JSON keys fail. |
| EV12 | Actual blocked SQL audit holds namespace authorization through read commit; concurrent revocation completes afterward and later GET/replay deny. |

Fixtures live only in integration_tests and use real disposable PostgreSQL,
TLS issuer and installed HTTPS service. No mocks substitute authorization,
database effects or network entry points. The older-migration resource selector
only supplies actual immutable007 SQL for upgrade testing.

## Commands and evidence state

Supported: Linux x86_64 / CPython3.14, reviewed hash-locked wheel closures,
`scripts/verify_foundation.py`, full offline OpenAPI checks (including the new
contract), `python -m unittest discover -s tests -v`, two byte-identical wheel
builds, installed-artifact verification, `python -m unittest discover -s
integration_tests -v`, frozen image build, bounded SBOM/image scans and required
QASCP Foundation Gate. All remain mandatory; dependency pins, timeouts and gates
are not relaxed. Exact-source run, counts, wheel/image digests and scan evidence
will be recorded in the candidate PR after execution.

[Native preparation record](evidence/event-local-2026-12-06.json) distinguishes
Windows preparation from supported evidence. The first foundation/unit attempt
exposed Windows default-decoding damage to candidate verifier separators. Edits
were reapplied from the exact UTF-8 baseline; foundation then passed and the
extra unit failure disappeared. The original failed outcomes remain in the
record. Three new pure command tests and Python AST checks passed. The full
validator still lacks openapi_spec_validator; cumulative Windows unit discovery
reports112 entries with six dependency/symlink errors, and integration discovery
has eight dependency import errors. No supported integration pass is claimed by native preparation.

First published sourceccd63ad passed177 unit plus115 integration checks/gate in
[run47685292075](https://github.com/ManeaAlShabrain/QASCP/actions/runs/47685292075).
Its bounded scans reported zero findings. The log also exposed two open-test-
connection ResourceWarnings after expected deferred-commit failures in EV08.
Exceptional test teardown now explicitly closes those connections, preserving
the actual commit-failure assertions. This changed candidate requires fresh
cumulative CI; the first run is historical evidence, not final-source proof. Missing dependencies, Windows
symlink privileges and failed/skipped checks remain explicit. This document's
pending state is an authoring-time snapshot; subsequent exact-source CI belongs
to its immutable-source PR verification packet, not an invented self-approval.

## Remaining scope and Arabic summary

Separate current-source security/architecture, substantive bilingual/source,
requirements and verification reviews plus owner package/phase decisions remain
required. MGRAPH-001 and INTAKE-001 retain their previous re-review states.
Controlled P2 event graph projection/receipts/checkpoints, full BANK-01,
correction/rebind/reconciliation and retention are still incomplete. P3 broker
resilience, customer data, production deployment and regulatory/rights acceptance
are outside this candidate. No new approvals or reviewer identities are asserted.

أُضيفت خطوة واضحة لإنشاء حدث دائم من ملاحظة مكتملة الربط. يتحقق النظام من
صلاحية المستخدم والمصدر والموصل في كل إنشاء وقراءة وإعادة محاولة. الحدث وسجل
التدقيق وإشعار outbox تُحفظ معًا؛ فشل أي جزء يمنع نجاح الإنشاء. الربط اليدوي
ليس تحققًا مستقلاً من هوية المصدر، والدليل الأصلي غير متاح للتحقق. إسقاط الحدث
على الرسم البياني ما زال معلقًا، ولم يُعتمد اكتمال BANK-01 أو خروج P2.
