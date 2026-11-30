# P2 — Core security data platform entry

Current2026-12-01: PR51 was merged at b1f7fa2 after its fixed45c5916 candidate
passed159tests and four separate AI reviews. Owner instructed continuation.
Begin V2-P2-03 with the [internal graph core](P2_GRAPH_CORE.md); database/HTTP
graph integration and package acceptance remain pending. Earlier dated entries
below retain their historical scope. No P2 phase-exit or P3 authorization.

Current2026-11-30: [V2-P2-01 internal acceptance](../governance/decisions/P2-PKG-01-ACCEPTANCE.md)
records actual reply/merge at the fixed reviewed source. Continue with
[V2-P2-02 inventory](P2_INVENTORY.md). P2 phase exit remains unapproved. Dated
earlier first-package preparation below is preserved as history, not current
claim that its tests/reviews remain unperformed.

Active2026-11-27 after actual [P1 approval](../governance/decisions/P1-EXIT-001-APPROVAL.md)
on4ece34ef1400068333e42bc34fd1c9fd887688de/treecbc8a3f69b20d387dbbabd42febb9024f0cced6f,
merged separately in #49. P2 exit is **NOT APPROVED**.

First package: V2-P2-01/#18, PRD-01/08/10, SEC-001..005, ENG-001..003,
P2-V01/02. [ADR-P2-001](../architecture/ADR-P2-001_TENANT_FOUNDATION.md)
defines scope, provenance/alternatives, trusted tenant context, actual database
roles, new foundation interface and mandatory tests before implementation.

Historical2026-11-29 preparation: FastAPI/OIDC/PostgreSQL code, migrations, original contracts,
installed-wheel tests and required CI are implemented in DraftPR50. Supported
tests exposed and corrected test TLS and stalled-database waits; fifteen live
integration tests subsequently passed. The image scan then rejected known
High/Critical dependencies. Image remediation and the separate review's OIDC
absolute-deadline correction are under retest; no package acceptance is claimed.
See [implementation, limits and preserved failures](P2_TENANT_FOUNDATION.md).
Initial discovery was download/inspection only, preceding installation; it was
not application validation or security/licence clearance. Bind current results
to their actual candidate SHA/tree, image and installed wheel.

P1 source/risk/architecture ratification and all nineteen internal package
assignments are actual owner decisions now, not missing preparation. Operational
High/Critical exposures remain unaccepted and feature-gated. Enterprise/production
human/competent-authority and external source rights holds remain intact.

## الحزمة الأولى

تبدأ P2 بحزمة V2-P2-01 بعد اعتماد P1 الحقيقي. يُتحقق أولًا من الإصدارات
والبصمات والتراخيص، ثم تُبنى الخدمة والتحقق من الهوية والترحيلات والعزل
وتُختبر بقاعدة بيانات فعلية ومؤسستين اصطناعيتين. لا يمثل تنزيل الاعتماديات
بناءً ناجحًا للتطبيق، ولا يُدعى تنفيذ اختبار لم يحدث. قبول هذه الحزمة وخروج
P2 ليسا حاصلين بمجرد بدء المرحلة.
