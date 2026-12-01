# P2 manual producer outbox capture

Status: implemented candidate; supported-platform CI and separate review pending
at authoring. This is the atomic producer portion of V2-P2-04, not completion
of observation intake/delivery or P2 exit. Base main is
34959bf959fe7951e6882bcb69453ab8f3e857fe, merged PR54. The previous exact graph
candidate65d86b5 had229 passed tests in
[run46564930060](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46564930060).
Those results describe that earlier candidate. Current results must be bound
to this candidate's actual source, tested merge/tree, wheel, and CI run in its PR.
Graph finding MGRAPH-001 remains ready for separate re-review as recorded in54.

## Interface and scope

[ADR-P2-006](../architecture/ADR-P2-006_MANUAL_OUTBOX.md) records original
design, alternatives, the1.0 event profile, privilege boundaries, and upgrade
semantics before implementation. Applicable IDs: PRD-02/08/10,
GOV-001..004, SEC-001..005, ENG-001..003; P2-V01/02.

The actual current-authorized manual-claim HTTPS producer remains the entry
point. New claims require one matching outbox event, its workload enqueue
audit, the original observation, domain claim, graph position, and original
human request audit to commit in one transaction. There is no broker call,
delivery acknowledgement, fake consumer receipt, or worker stub. Stored events
persist without a downstream service. Identical replay creates no additional
event; conflict remains409. Response contracts and original evidence status
remain unchanged. No external dependency or frozen contract is changed.

The internal invoker-security `qascp.outbox_document` view serializes actual
records using [outbox-event1.0](../../contracts/qascp-2/outbox-event.schema.json).
The event's producer workload is the database login; the separate linked
request audit retains its original actor. The payload reference is an internal
manual-observation URN, not a public URL. No consumer access surface is added.
Tenant RLS, composite FK bindings and restricted grants apply independently
of the absence of a public enumeration route. Private SQL credentials and the
whole application/DBA remain trusted as in the earlier database profile.

Migration005 leaves001..004 unchanged and adds no retroactive events for old
facts. A pre005 identical replay remains valid and returns the old identifier
without fabricating delivery history. New0.5 producer writes against schema004
fail closed before success. No operator backfill or delivery-state transition
is implicitly authorized by installing this migration.

## Actual-entry-point regression requirements

The existing installed HTTPS graph integration class adds these seven cases:

| Test | Required evidence |
| --- | --- |
| 15 | Actual new HTTPS claim produces a schema-valid1.0 document; exact received bytes/digest, observation reference, claim version, original human audit and actual workload enqueue audit agree. |
| 16 | Two concurrent identical HTTPS requests produce201/200, one event/audit; further identical replay and changed-octet409 preserve that event. |
| 17 | Failed outbox insertion or workload enqueue audit rolls back observations, claims, state, human audit, event and workload audit. |
| 18 | Failed original human audit rolls back already captured event and workload audit as well as domain/state changes. |
| 19 | Disabled capture trigger is detected by the producer; no successful orphan claim is acknowledged. |
| 20 | Two actual synthetic tenants remain isolated through table and invoker-view reads, forged tenant GUC and composite references; runtime cannot mutate/truncate events or read/mutate/truncate audit; metadata role cannot read the document view. |
| 21 | Actual nonempty schema004 upgrade preserves original rows, membership, migration hashes and audit links; creates zero historical events; old replay remains200, new HTTPS assertion201 captures one event and both claims remain queryable. The prior004 fact is an explicitly labeled SQL fixture outside runtime, not a claimed execution of the previous HTTP artifact. Also verifies that the new producer cannot write new facts before005. |

The earlier graph upgrade case13 continues from003 through004 and005. All
earlier tenant, inventory, snapshot, codec, cursor, graph, HTTP/OIDC and P1
checks remain cumulative. Provisioning after005 and grants during upgrade are
exercised by the normal fresh and upgrade labs. The supported recipe remains
Linux x86_64/CPython3.14 with existing hash-locked wheels, full validators,
two matching wheel builds, installed-artifact verification, real TLS
PostgreSQL/OIDC/HTTPS, bounded image/dependency scans, SBOMs and required gate.
No check or timeout is relaxed.

## Limits and review state

First candidate3cda55da68bd922a04875d809a11238e6d482b6b passed162 foundation
and74 real integration tests in
[run46714419402](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46714419402).
Its required image scan then failed: CVE-2026-124709 was rated HIGH for
libcrypto3/libssl3 at3.5.9-r1; the report also retained LOW CVE-2026-107493.
The scanner identifies Alpine3.5.9-r2 as the fixed package release. No severity
suppression, QUIC applicability waiver, or passing gate is claimed. Candidate
discovery now also records completion time and the decompressed index digest;
it still downloads without installation. Actual official package hashes,
distribution provenance and unchanged Apache-2.0 notice must be checked before
freezing the corrected pair. The required final tests/scans remain pending.

[The preserved failed-candidate record](evidence/manual-outbox-scan-history-2026-12-01.json)
retains the actual source/tree, failed gate, scan digest and findings. Actual
download-only [discovery46715342328](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46715342328)
at sourceaf088ea2c5a1f17a091b1cf766aebe33586cfcf3 returned official Alpine
libcrypto3/libssl3 **3.5.10-r0**, with exact hashes now frozen in the
[image input receipt](p2-image-patch-receipt.json). The existing OpenSSL notice
was compared byte-for-byte with upstream3.5.10 LICENSE.txt and is identical;
the Apache-2.0 notice is retained. Other package hashes/base image remain
unchanged. This is an existing dependency security update; no new dependency
or license family is introduced. Final offline signature verification,
supported tests and bounded scans must pass for the new exact candidate.
The earlier receipt and failed image are preserved by immutable history;
their outcomes are not relabeled. The advisory's upstream and scanner severity
differences do not suppress the existing required High/Critical gate.

External connector authorization and normalization, delivery leases/acks,
current workload reauthorization for attempts, retry/dead-letter/operator
replay, consumer deduplication, retention/reconciliation and BANK-01 remain
pending. This capture slice makes no queue-availability, delivery-latency,
exactly-once consumption, source-completeness, or operational SLO claim.
No P3 work, customer connection, production mutation, package acceptance or
P2 exit is recorded. Required separate AI review processes and owner decision
remain distinct from implementation, passing tests and merge; later human
enterprise/regulatory gates remain binding.

## ملخص النطاق

تضيف هذه الحزمة سجل Outbox لكل علاقة يدوية جديدة ضمن معاملة قاعدة البيانات
نفسها مع الملاحظة والعلاقة والتدقيق. لا تنشئ إعادة الطلب المطابق حدثًا جديدًا،
ويُلغى التغيير إذا تعذر حفظ الحدث أو التدقيق المطلوب. لا يُعاد اختلاق أحداث
للسجلات القديمة أثناء الترقية. إرسال الأحداث والموصلات وإعادة التسليم والقبول
الرسمي وخروج P2 ما زالت أعمالًا معلّقة، وتُربط نتائج الاختبار الفعلية بالنسخة
المنشورة في طلب المراجعة.
