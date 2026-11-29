# V2-P2-01 - Tenant foundation implementation and validation

2026-11-27. Internal synthetic development only. PR #50; active phase P2.
PRD-01/08/10; GOV-001..004; SEC-001..005; ENG-001..003; P2-V01/02.
Implementation is not package acceptance or P2 exit. P2-02..06 remain separate.

## Implemented boundary

The installable `qascp-foundation` wheel exposes process-only `/live` and
`GET /api/v2/tenancy/current`. The latter requires one Bearer access token with
`typ=at+jwt`, RS256, exact configured issuer/API audience, valid integer dates,
lifetime at most3600s, subject and trusted issuer `amr` containing `mfa`.
Clock leeway30s; key cache60s; unknown-key refresh limited5s. Discovery and JWKS
run in a secret-free isolated child process under one total3s deadline, including
refresh coordination. Timeout kills/reaps the process; cached valid keys do not
wait for refresh. This is an explicit
issuer integration profile: an issuer must truthfully attest MFA for that API
access token. Browser ID tokens are rejected. TLS discovery/JWKS stays on the
configured origin, with no redirects, proxies or token-supplied URLs.

The selector is a canonical UUID. Server-owned issuer+subject membership,
active status, human actor type and `tenancy:read` permission determine access;
token role/tenant claims grant no authority. Membership is locked through
`qascp.lock_membership` until profile read and required audit commit. This
separate definer belongs to the tenant-table owner under FORCE RLS; the metadata
definer belongs to a distinct NOLOGIN metadata-only principal. Both fix their
search path and evaluate the original SESSION_USER. Runtime receives no UPDATE
grant merely to lock membership. Revocation commits before a subsequent request
and invalidates that request even if the JWT is still valid.

Per-tenant logins have no role memberships, table ownership, BYPASSRLS,
superuser, role/database creation, replication, TEMP or schema-create privileges.
FORCE RLS requires fixed SESSION_USER binding AND transaction-local tenant GUC.
Composite audit-to-membership keys prevent cross-tenant actor references.
Runtime may only read profile/membership, invoke the constrained lookup and
insert same-tenant audit. It cannot read/update/delete/truncate audit or mutate
membership. Pool count is configured (max16tenants), max4connections/tenant,
max32waiters,3s acquisition/connect timeout. Transactions bound statement/lock/
idle timeouts; rollback/reset precedes reuse. TLS database connections require
verify-full and a configured root CA.
Client protocol waits are also bounded3s and failed connections are closed,
because a paused server cannot enforce its own statement timeout. Unknown commit
outcomes return503, never success; a future write API will need its own durable
idempotency/reconciliation design rather than treating a timeout as rollback proof.

Append-only storage is not cryptographic nonrepudiation: stolen tenant DB
credentials can fabricate same-tenant inserts/attribution. RLS limits that login
to its tenant; whole service compromise can expose all configured credentials.
The internal risk holds remain. No customer/production access, deployment,
enterprise-scale pool claim, operational backup/retention acceptance or regulatory
approval is provided by this package. Later tamper-evident custody and operational
recovery need their own tests/authorization.

## Controlled inputs

[Exact receipt](p2-input-receipt.json) records official PyPI URLs, downloaded
wheel hashes, transitive versions, licence-file hashes, native library filenames,
advisory state and PostgreSQL linux/amd64 manifest digest. Discovery initially
[failed](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46029667723)
on setuptools' legitimate nested vendored METADATA; the parser now selects only
the root distribution. The subsequent receipt run46030614878 succeeded without
installing/executing the downloaded wheels. Receipt review precedes installation.

Declared families reviewed for unmodified internal installation: MIT/MIT-0,
BSD-2/3, Apache2, PSF2, test-only certifiMPL2, Psycopg/poolLGPL3. Retain upstream
notices. No library is modified/rebundled in the QASCP wheel; no customer binary
redistribution or legal clearance is asserted. Bundled native components are
identified but their full component/NOTICE/patch provenance is not exhaustively
established by Python package metadata. That limitation remains explicit before
any deployment/distribution acceptance.

Build backend setuptools84.2.1/wheel0.48.0 and build1.6.1 closure are hash locked.
Trivy0.76.2 is an unmodified Apache2-licensed CI tool from the official release,
archive SHA256bc0fc726e017b8927a62b2d3531d7a84ee01769daf5c99ed866dced54089fdbf
as reported by GitHub release metadata. The official upload-artifactv7.0.2 action
is pinnedcf430e030ddbb5b0abf93d22962f4752f3646cd9; checkout pin is retained.
Runner image, scanner vulnerability DB and external advisory state are observed
dynamic inputs, not falsely claimed frozen/reproducible across dates.

## Supported clean validation

Linux x86_64, CPython3.14, Docker daemon and HTTPS egress to official PyPI,
GitHub/Docker registries and scanner advisory databases. Windows is not a
supported runtime validation host; local checks cannot replace this job.

```sh
python3 -m venv .venv-p2-build
.venv-p2-build/bin/python -m pip install --isolated --no-deps --only-binary=:all: --require-hashes -r requirements-p2-build-linux-cp314.lock
.venv-p2-build/bin/python -m pip check
python3 -m venv .venv-p2
.venv-p2/bin/python -m pip install --isolated --no-deps --only-binary=:all: --require-hashes -r requirements-p2-test-linux-cp314.lock
export SOURCE_DATE_EPOCH=1795737600
.venv-p2-build/bin/python -m build --wheel --no-isolation --outdir .p2-dist
.venv-p2-build/bin/python -m build --wheel --no-isolation --outdir .p2-dist-repeat
cmp .p2-dist/*.whl .p2-dist-repeat/*.whl
.venv-p2/bin/python -m pip install --isolated --no-deps --no-index .p2-dist/*.whl
.venv-p2/bin/python -m pip check
.venv-p2/bin/python scripts/verify_p2_inputs.py
python3 scripts/prepare_p2_image.py
.venv-p2/bin/python -m unittest discover -s integration_tests -v
```

The harness generates ephemeral CA/TLS/signing keys and random credentials,
starts the exact patched PostgreSQL image ID in a disposable loopback-only container,
bootstraps distinct roles, applies migrations, provisions two synthetic tenants
with repeated subject/actor IDs, and starts the installed wheel's HTTPS entry
point in isolated Python outside the source directory. Fixtures never enter the
installed artifact. Initial-schema installation/idempotence/drift rejection are
tested; no upgrade from a nonexistent prior runtime release is claimed.

CI additionally runs all P1 validators/regressions, full foundation OpenAPI
validation, two builds/byte comparison, installed-version checks, CycloneDX SBOM,
actual Python-SBOM and image vulnerability scans. High/Critical scan findings or
scanner errors block the gate. Retained wheel/SBOM/scan artifacts expire after
30days on GitHub; download/retain the acceptance candidate before expiry.
No scanner's coverage is exhaustive. Unexecuted checks remain pending, and
failed iterations remain in Actions history.

## Explicit operator paths

Bootstrap is a one-time DBA action on a new authorized database, through
`scripts/p2_operator.py bootstrap` with a private0600JSON file selected by
QASCP_OPERATOR_FILE containing `admin_dsn` and `migrator_password`. Bootstrap
creates NOLOGIN owners and a dedicated non-superuser migrator, revokes public
database CONNECT/TEMP/CREATE and schema CREATE; it deliberately fails on a
preexisting conflicting role/database state. It is not an idempotent upgrade.

Run `qascp-migrate` with QASCP_MIGRATION_DSN for qascp_migrator only. The migrator
can alter schema through owner membership; it has no tenant login binding, so
FORCE RLS denies tenant reads. This DDL authority is operator-only and must never
be mounted in the service. Migrations use one transaction/advisory lock and
refuse checksum/history drift. Restore from backup is outside this first package.

Provision through `scripts/p2_operator.py provision`, using that private operator
file with `admin_dsn` and a `tenant` object containing canonical `tenant`, random
`password`, `display_name`, exact `issuer`, `subject` and canonical `actor`.
It atomically creates a new role, immutable tenant binding, profile and initial
human membership. Existing/conflicting identities fail; no runtime seed path.
The same transaction appends a restricted tenant operator audit, validated against
audit-event1.0. Bootstrap role/grant creation similarly commits an attributable
noncustomer ledger event under bootstrap-audit0.1. Any required audit write failure
rolls back the roles/grants and related data. CLI success emits only committed
event/correlation IDs (and tenant ID for provisioning), never credentials.
Database SESSION_USER is recorded as a workload/technical principal; it does not
identify the human operator or fabricate that person's approval. Runtime roles
cannot read/insert/update/delete/truncate either operator ledger. The offline DBA
is an explicit privileged initialization trust root, can bypass RLS/tamper with
storage and is never described as the metadata-only lookup role. Keep its secrets
outside the service. Customer management services need later capability separation
and independent human/operational approval before that different scope.
The privileged operator must validate authorized owner identity/MFA issuer profile
before provisioning. No sample credentials or automatic admin membership exist.

Runtime configuration: QASCP_OIDC_ISSUER, QASCP_OIDC_AUDIENCE, optional
QASCP_OIDC_CA_FILE; private0600QASCP_TENANT_CONNECTIONS_FILE mapping tenant UUID
to DSN. Every DSN must explicitly supply only host,port,dbname,user,password,
sslmode=verify-full,sslrootcert,connect_timeout=3. The login must equal
qascp_t_ followed by the tenant's32hex digits. No PG service/options injection.
Ambient PG-prefixed environment variables are rejected. Operator/migrator paths
use the same explicit TLS-only DSN profile and require separate credentials.
Set QASCP_TLS_CERT, QASCP_TLS_KEY, optional QASCP_PORT(default8443); qascp-serve
binds127.0.0.1, disables request access logs/proxy-header trust/docs/debug.
External exposure/load balancing and deployment topology are not accepted here.

## Corrective validation history2026-11-29

| Evidence | Actual result and correction |
|---|---|
| [46032435878](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46032435878), [46032687077](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46032687077) | Installed-wheel builds passed; test service setup failed,0integration tests. Generated certificates were corrected to include strict CA key usage, SKI/AKI and server EKU. TLS verification was retained. |
| [46205566577](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46205566577) |14/15live integration cases passed; paused PostgreSQL left the request waiting. Added bounded Psycopg protocol waits and connection discard. |
| [46205664650](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46205664650) |15/15live integration cases passed, two wheel builds matched; image scan rejected High/Critical libxml2 and old Go runtime in gosu. Python-distribution SBOM scan reported no vulnerabilities, with native-library coverage limits retained. Gate failed correctly. |
| [46205937300](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46205937300) | Signed Alpine update candidates downloaded/identified without installation; exact hashes/version/licence metadata frozen in [patch receipt](p2-image-patch-receipt.json). |
| Separate security review atde43bab/treeab08e287 | SA-01 confirmed inactivity-timeout/global-lock weakness; SA-02 identified missing signature/TLS/redirect negatives. Implementer corrections use a killable/reaped fetch process, cache-fast path and actual negative/concurrent tests. READY FOR RE-REVIEW; no implementer VERIFIED FIXED verdict. |

The original official image is retained as the pinned base/provenance, not
accepted unpatched. The original recipe updates signed libxml2-r5 and replaces
the old Go-based privilege-drop binary with signed native su-exec0.3-r0. No CVE
ignore list, severity downgrade, scanner exclusion or privilege-drop bypass is
used. Real PostgreSQL UID is tested nonzero. The built image ID is shared by
integration tests, full image scan and CycloneDX inventory; its exact SHA and
scanner results must be retained with the candidate. Only synthetic internal use
is considered; upstream binary redistribution obligations remain uncleared.

Follow-up [46206817479](https://github.com/ManeaAlShabrain/QASCP/actions/runs/46206817479)
at9008979 passed117foundation+20integration tests, repeat-build comparison and
the required High/Critical gate. It still reported6Medium+4Low OpenSSL entries
(five distinct CVEs repeated across two packages), not zero vulnerabilities.
Signed libcrypto3/libssl3 fixes3.5.9-r1 were downloaded without installation in
46207033151, reviewed under upstream Apache2 terms, then frozen for the current
test image. The licence is retained alongside the other notices. Current-source
retest/scan and separate review remain required. See the exact
[preserved iteration history](evidence/p2-validation-history-2026-11-29.json).

Separate review at5ae40bf identified SA-03/HIGH after its117+20/zero-reported-scan
success: delivered bootstrap/provisioning access-control changes lacked required
atomic audit evidence. Full historical specialist reports are retained in PR50
comments7248315488/7248316098/7248316628/7248317206 with original byte/hash envelopes.
The implementer added both ledgers and tests20..22: actual event/contract/actor
verification, real provisioning-audit constraint failure with complete role/binding/
profile/membership rollback, and an isolated PostgreSQL cluster proving bootstrap
audit failure rolls back roles and ledger, then recovers successfully. These are
test-only injected storage-constraint failures, not claimed physical disk outages.
SA-03 remains READY FOR RE-REVIEW until a separate reviewer verifies the new
fixed-source execution. Passing earlier tests never overrides a new mandatory gap.

Atc93a4c,117+23checks and both reported scans passed and separate review verified
bootstrap/provisioning fixes. Final review then correctly extended SA-03 to the
delivered schema migrator: version/hash/time alone did not attribute security DDL.
Current migrator writes a restricted migration-audit0.1 event on every applied or
idempotent run, with actual authenticated technical actor, action/resource/outcome,
policy, time/event/correlation IDs, canonical manifest digest and applied/verified
versions. Deferred version-to-audit FK and the same transaction bind DDL, version
rows and audit. Runtime gets no grants. CLI prints only a committed receipt.
Tests23/24 use real CLI and database constraints to verify attribution/no-op
history, failure rollback of new DDL/version/audit, and recovery. The implemented
correction remains READY FOR RE-REVIEW at the new fixed source; older successful
runs are not relabeled. Privileged migrator/DBA tamper capability is explicit.

LocalWindows3.14.4 check history: foundation and two new discovery regressions
passed; full unittest discovery52entries/46passed/6errors/0skips, with missing
jsonschema/OpenAPI imports and WinError1314symlink privilege. No local Linux,
PostgreSQL, installed-app or scan success is inferred. Hosted supported results
must be separately bound. The [36-row scope disposition](P2_TENANT_REQUIREMENT_COVERAGE.md)
distinguishes current tests, inherited decisions and later mandatory evidence.

## ملخص التنفيذ وحدوده

بدأت P2 بموافقة موثقة على P1 للتطوير الداخلي فقط. تتطلب قراءة المؤسسة الحالية
رمز وصول موقّعًا لجمهور API المحدد، وإثبات MFA من مُصدر الهوية الموثوق، وعضوية
بشرية نشطة وصلاحية محفوظة في الخادم. تُربط هوية دخول قاعدة البيانات بمؤسسة ثابتة
وسياق المعاملة معًا؛ تغيير محدد المؤسسة وحده لا يمنح الوصول. يكتمل تسجيل التدقيق
قبل إعادة النجاح، وفشله يمنع النجاح. مفاتيح الاختبار والبيانات الاصطناعية تبقى
خارج الحزمة المثبتة. صلاحية DDL منفصلة عن حسابات التشغيل. لا يثبت التخزين الإلحاقي
وحده صحة الإسناد عند سرقة بيانات دخول المؤسسة. قبول هذه الحزمة وخروج P2 وموافقة
الإنتاج والجهة التنظيمية قرارات مستقلة؛ ولا يُدعى نجاح أي اختبار قبل تنفيذه.

وتُسجّل تهيئة قاعدة البيانات وإنشاء المؤسسة وعضويتها الأولى ضمن المعاملات
نفسها، مع معرّف حدث وترابط بعد الالتزام. فشل التدقيق يمنع اكتمال التغيير.
تُسجّل هوية دخول قاعدة البيانات بوصفها هوية تقنية، ولا تُختلق هوية بشرية أو
موافقة للمالك. حساب DBA جذر ثقة مميز خارج الخدمة؛ يمكنه تجاوز سياسات الصفوف
وتغيير البيانات والسجلات، ولا يُدعى أنه حساب البيانات الوصفية محدود الصلاحيات.

ويُسجّل تشغيل أداة ترحيل المخطط أيضًا، حتى عند التحقق دون تطبيق إصدار جديد،
بهويتها التقنية الفعلية وإجراءها ونتيجتها وبصمة الإصدارات ومعرّفات الحدث والترابط.
تلتزم تغييرات DDL وسجل الإصدارات والتدقيق معًا؛ فشل التدقيق يمنع اكتمالها،
ولا تُصدر الأداة إيصال النجاح قبل الالتزام. الاختبارات الاصطناعية لا تمنح
قبولًا لترقية مخطط عميل أو صلاحية نشر إنتاجي.
