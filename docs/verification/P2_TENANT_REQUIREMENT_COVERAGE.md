# V2-P2-01 - Criterion applicability and evidence scope

2026-11-29; PR50; Internal Development Readiness only. These36criteria comprise
17governance requirements,10product requirements,5P1 packages and4P1verification
criteria. They are not36distinct machine-register requirements. This is a scope
and evidence disposition, not a blanket PASS or owner/phase acceptance.
Actual candidate/run/artifact/review binding is retained in PR50 after checks.
P1source4ece34ef and actual P1-EXIT-001 remain inherited decisions, not P2 tests.

| Criterion | Current scope/evidence and remaining boundary |
|---|---|
| QASCP-GOV-001 | P1 prerequisite actually recorded; P2_ENTRY/ADR identify onlyV2-P2-01. No P2exit/P3start. |
| QASCP-GOV-002 | Original runtime/tests/recipe and ADR/input receipts; native-component and redistribution rights limits remain. |
| QASCP-GOV-003 | PR50 security-sensitive CI/contracts; affected bilingual/source review, current checks and active rule observation required. |
| QASCP-GOV-004 | Actual internal owner plus four separate AI processes; implementer supplies evidence, owner decides; no human-independence claim. |
| QASCP-SEC-001 | Actual HTTPS/OIDC/membership/selector allow-deny and isolated liveness tests01..04/12..18/99. |
| QASCP-SEC-002 | Real PostgreSQL roles/FORCE RLS/composite FK/joins/pool reuse/metadata separation tests05..10/17/19/99. |
| QASCP-SEC-003 | Current profile/audit tenant scope and no-store; search, queues, graph, exports and AI retrieval remain later surfaces. |
| QASCP-SEC-004 | MFA/API purpose, current membership, least privilege, private configuration, synthetic fixtures, strict TLS and negative tests; full secret rotation, access-review/retention/recovery acceptance remains future work. |
| QASCP-SEC-005 | Access audit01/06/09, atomic bootstrap/provision20..22 and migration/no-op23/24 attributable ledgers, actual audit-constraint rollback/recovery and runtime-denial tests; custody/retention/outbox remain later, no privileged-actor nonrepudiation claim. |
| QASCP-AI-001 | Continuing no-production-credentials/execution restriction. No AI executor delivered; P4/P5 tests remain mandatory. |
| QASCP-AI-002 | No model/retrieval implementation; P4 evaluation and permission/abstention evidence remain. |
| QASCP-ENG-001 | Complete supported wheel/entry/config/failure paths, separate code review and installed-artifact tests; no missing-domain stub claim. |
| QASCP-ENG-002 | Mandatory cumulative P1+actual installed HTTPS/OIDC/PostgreSQL suite at current source; any failure/missing result blocks acceptance. |
| QASCP-ENG-003 | Hash-locked three closures, official provenance/patch receipts, two builds/cmp, wheel hash, exact imageID, SBOM/scans; native-client closure/rights/operational deployment limits remain explicit. |
| QASCP-OPS-001 | Initial install tested underP2-V02; no customer deployment. Prior-release upgrade unavailable because this is first runtime; operational backup/restore/SLO/incident gates remain. |
| QASCP-CMP-001 | Existing metadata/design applicability only; no bank/entity/rights/regulatory approval. |
| QASCP-REL-001 | Failing/missing checks and review blockers prevent acceptance; no isolation/auth/audit exception. |
| PRD-01 | Foundation prerequisite only; graph/inventory delivery and overall PRD-01 acceptance remainV2-P2-02/03/05 andP3. |
| PRD-02 | Observation intake not delivered; V2-P2-04/05 and replay/projection tests remain. |
| PRD-03 | No contextual reasoning/model delivered; P3/P4 remain. |
| PRD-04 | No assurance evaluator delivered; P5 remains. |
| PRD-05 | Human-control restriction retained; P4 approval boundary/P5 workflow remain. |
| PRD-06 | Access audit contributes only; case/history reconstruction remainsP3/P5. |
| PRD-07 | No compliance claim; entity source applicability/export/custody delivery remains. |
| PRD-08 | Reproducible initial internal wheel/image installation contributes evidence; no enterprise operational/SLO/recovery acceptance. |
| PRD-09 | No UI delivered or accessibility/RTL acceptance; V2-P2-06 remains required beforeP2exit. |
| PRD-10 | Recurring ADR/provenance/alternatives/rights record applies to this new interface, runtime, image recipe and dependencies. |
| V2-P1-01 | Inherited actual approved internal product scope at4ece34ef; no redesign of all24domains claimed. |
| V2-P1-02 | Inherited exact18contract/design acceptance; P2foundation contract is separately versioned, frozen business contracts unchanged. |
| V2-P1-03 | Inherited bounded bilingual/source disposition; external rights/entity holds remain. |
| V2-P1-04 | Accepted historical P1CI evidence; changed gate/interfaces require fresh regression and reviewer disposition. |
| V2-P1-05 | Actual P1approval supports entry only; do not request duplicate P1approval or infer P2exit. |
| P1-V01 | Prior approved baseline plus current foundation/OpenAPI/document/source checks and separate bilingual review. |
| P1-V02 | Prior approved design plus changed OIDC/DB/operator/build/CI boundary review. |
| P1-V03 | Current successful required gate and rule observation; historical negative merge test remains historical, no new negative test claimed. |
| P1-V04 | Actual P1decision retained; package acceptance and phaseP2exit remain distinct pending decisions. |

Current P2-V01/02 evidence covers every delivered tenant surface; not all later
P2phase criteria. BANK-01 asset-to-event-to-audit, graph, intake and bilingual
command center remain unimplemented required packages. No performance, banking
integration, external compliance or production-safety acceptance is inferred.

هذه مصفوفة نطاق وأدلة، وليست إعلان نجاح شامل. تتضمن 36 معيارًا من أنواع
مختلفة؛ قبول تصميم P1 لا يُعد اختبارًا لتشغيل P2. تُراجع فقط الحزمة المنفذة،
وتبقى الحزم اللاحقة وقرار خروج P2 والموافقات البشرية للإنتاج والالتزامات
التنظيمية مطلوبة في مواضعها. أي فحص إلزامي فاشل أو مفقود يمنع القبول المعني.
