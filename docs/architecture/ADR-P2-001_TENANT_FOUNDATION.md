# ADR-P2-001 — Authenticated tenant foundation and controlled input adoption

Date2026-11-27. PhaseP2/V2-P2-01; P2-V01/02; PRD-01/08/10,
GOV-001..004, SEC-001..005, ENG-001..003. Prior approval:
[P1-EXIT-001](../governance/decisions/P1-EXIT-001-APPROVAL.md).
Status2026-11-29: IMPLEMENTED CANDIDATE / CORRECTIVE VALIDATION IN PROGRESS.
The initial input-discovery stage below is retained as provenance. See the
[implementation and failure record](../verification/P2_TENANT_FOUNDATION.md).
No package or P2 phase acceptance is claimed by preparing this ADR.

## Scope and interfaces

Build the first modular FastAPI service and tenant PostgreSQL foundation.
The accepted P1 four-operation business contract stays byte-preserved until
its dependent packages are implemented. Add a separately versioned foundation
contract for GET /api/v2/tenancy/current and isolated GET /live; no asset,
observation, graph or production-action endpoint is stubbed or falsely shipped.
The former returns the currently authorized tenant profile, and records actual
access audit evidence. Liveness returns process state without any tenant query.
No public auto-doc/config/debug surface or synthetic runtime fallback is enabled.

## Security choices

- OIDC discovery/JWKS only from operator-configured HTTPS issuer and its exact
  allowed origin, TLS verified; no token-supplied URL or redirect. RS256-only
  bounded RSA keys, explicit issuer/audience/expiry/issuance/subject validation,
  human MFA claim and current server-owned membership/permission required.
  Bounded cached keys and rate-limited unknown-key refresh are explicit; key
  revocation lag is bounded by cache expiry, not falsely claimed instantaneous.
  Only API access tokens with typ=at+jwt are accepted. A disposable, secret-free
  process fetches discovery/JWKS under a total3s kill/reap deadline; a slow DNS,
  header or body exchange cannot retain an abandoned fetch thread. Unexpired
  cached-key verification does not wait behind refresh. Refresh coordination
  also shares that deadline and remains rate limited.
- Per-tenant nonowner/non-superuser/non-BYPASSRLS database login and bounded
  connection pool for the two-tenant lab. A SECURITY DEFINER metadata function
  derives the fixed tenant binding from SESSION_USER, has a fixed search path
  and no tenant-table grants. Policies require BOTH role binding and transaction
  tenant context. Forging SET qascp.tenant_id alone cannot switch tenants.
- Shared application role plus freely writable tenant GUC was rejected as the
  sole database authority because stolen/raw SQL access could forge that GUC.
  Per-tenant roles add credentials/pool management overhead; no enterprise
  scale claim. A later pooled-capability design needs separate review/tests.
- Tenant profile, membership, composite references and append-only access audit
  use FORCE RLS. Sensitive required audit failure rolls back the operation;
  runtime roles cannot update/delete audit, migrate, create roles or assume
  another tenant role. Metadata management has no tenant-record access.
- Schema migrations are checksum-versioned, transactionally applied under an
  advisory lock, using distinct operator/migrator credentials. Runtime startup
  does not migrate, seed users or create tenant roles. Synthetic identities,
  TLS/signing keys and fixtures belong only in the integration test harness.

## Dependency alternatives, provenance and adoption boundary

FastAPI and PostgreSQL are already conceptually selected by the accepted P1
design. Psycopg3/pool is selected over a new ORM or handwritten database driver:
parameter binding, transactions and pool lifecycle are explicit, with fewer
layers to obscure role/context tests. PyJWT plus cryptography is selected over
handwritten JWT/RSA verification. Uvicorn serves ASGI; HTTPX is test-only.
No external application source or example keys are copied.

Current direct-version candidates are discovered from official PyPI metadata;
known reference releases include FastAPI0.165.0, PyJWT2.15.1, psycopg3.3.9 and
pool3.3.3. PostgreSQL18.7 is the supported18minor observed at the official
versioning table. Discovery resolves exact LinuxCP314 wheels, transitive versions,
published hashes, yanked/advisory state and embedded licence-file identities
WITHOUT installing or executing those wheels. Official Docker manifests resolve
the exact linux/amd64 PostgreSQL image digest. Only after reviewing that receipt
are exact locks/image adopted and installed for synthetic validation.

Licence families are not flattened: Psycopg/pool LGPL-3.0-only; crypto
Apache-2.0 OR BSD-3-Clause; API/JWT/server/test tools use their declared licences.
Unmodified separately installed libraries retain upstream licence material.
No third-party library source modification, customer binary redistribution or
legal clearance is authorized. The explicit disposable internal test-image
security update below is permitted within that synthetic scope, with upstream
licence notices retained. Unknown/conflicting rights or active advisories block
the affected adoption. Actual deployment/distribution licence/NOTICE/source
duties require their own rights review and artifact inventory before that use.

## Primary references actually consulted

- https://pypi.org/project/fastapi/ — observed0.165.0/CPython3.14.
- https://pypi.org/project/PyJWT/ and https://pyjwt.readthedocs.io/en/stable/api.html
- https://pypi.org/project/psycopg/ and https://pypi.org/project/psycopg-pool/
- https://github.com/psycopg/psycopg/blob/3.3.9/LICENSE.txt
- https://www.psycopg.org/psycopg3/docs/advanced/pool.html — versioned release
  behavior must be checked; live docs currently identify a development version.
- https://www.postgresql.org/support/versioning/
- https://www.postgresql.org/docs/18/ddl-rowsecurity.html
- https://openid.net/specs/openid-connect-discovery-1_0.html
- https://github.com/docker-library/official-images/blob/master/library/postgres

Local Windows has no docker/psql and direct PyPI egress failed with URLError.
Supported hosted Linux validation will run the actual database/network tests;
no local DB or dependency-enabled execution is fabricated.

## Image correction decision2026-11-29

Actual scan46205664650 rejected the initial official PostgreSQL image: libxml2
2.13.9-r2 and the Go1.24.6 runtime embedded in gosu contain High/Critical
findings. Do not suppress them or infer safety from release recency. Frozen
[signed-package candidates](../verification/p2-image-patch-receipt.json) were
downloaded without installation in46205937300, then reviewed: libxml2
2.13.9-r5 and su-exec0.3-r0, both declared MIT. Primary licence text consulted
at https://github.com/ncopa/su-exec/blob/master/LICENSE and
https://github.com/GNOME/libxml2/blob/master/Copyright; retain upstream terms.

Use an original minimal test-image recipe on the same pinned PostgreSQL base:
verify exact APK hashes and repository signatures, update libxml2 and replace
the obsolete gosu executable with the native UID/GID dropper. The existing
entrypoint invokes its compatible gosu path through a symlink; no third-party
application source is copied into QASCP. No root PostgreSQL process is allowed.
Do not merely remove scan targets or bypass privilege dropping. Compare
rebuilding gosu with a new Go toolchain (larger compiler/module supply chain)
and accepting the old image (rejected; known mandatory blockers). The patched
image ID must be identical in actual integration tests, scan and SBOM evidence.
This is a disposable internal test dependency, not a customer release image.
Actual retest/scan and separate reviewer disposition remain mandatory.

Follow-up: the corrected9008979 candidate passed117foundation+20integration
tests and the High/Critical gate, but retained6Medium+4Low scan entries across
libcrypto3/libssl3,3.5.9-r0. Do not label it vulnerability-free. Their available
3.5.9-r1 fixes were downloaded in46207033151 before adoption, then frozen in the
current receipt. Install both signed/hash-verified APKs in the same internal
test recipe; preserve the Apache2 licence from
https://github.com/openssl/openssl/blob/openssl-3.5.9/LICENSE.txt.
This resolves avoidable dependencies rather than requesting an unneeded risk
deferral; actual final scan results remain required and separately reviewed.

## Operator audit correction - SA-03

Separate review at5ae40bf confirmed a mandatory omission despite successful CI:
bootstrap/provisioning change access control and therefore need actual audit now.
Bootstrap writes a restricted noncustomer ledger in the same transaction as role/
grant creation. Provisioning writes a FORCE-RLS tenant operator audit in the same
transaction as role, binding, profile and initial membership. Required audit failure
rolls everything back. Success returns only committed event/correlation identifiers.
Tenant runtime roles receive no operator/boot ledger grants. The former follows
the frozen audit-event1.0 shape; the latter has separate bootstrap0.1 scope because
no tenant exists yet. Actor=db:SESSION_USER/actor_type=workload records the actual
authenticated technical principal, not an invented human or owner approval.

Distinguish the metadata-only NOLOGIN lookup principal from the offline DBA
initialization trust root. A DBA can bypass RLS/change schema, tenant rows and
audit; it is never claimed isolated or incapable of tampering. Those credentials
remain outside the HTTP runtime. Runtime/definer isolation is enforced and tested;
initialization is a privileged synthetic-only operator boundary. Any externally
deployed management/metadata service needs separate capability separation,
human/operator authority, audit custody and review; this package grants none.
Append-only runtime permissions are not cryptographic protection against DBA
compromise. Do not silently reuse this initialization path as a customer service.

The same SEC-005 rule applies to the actual migrator, not only bootstrap and
provisioning. Separate final verification atc93a4c found the old version/hash/time
ledger insufficient for attribution. Every migrate invocation, including
idempotent verification/privilege enforcement, now appends a restricted
noncustomer migration0.1 event with the authenticated db:qascp_migrator/workload,
policy version, action/resource/scope/outcome, time/event/correlation, canonical
manifest digest and applied/verified versions. Version rows reference the event
through a deferred FK. DDL, version rows and required audit commit together;
CLI receipt is emitted only after commit. Runtime cannot access either ledger.
Privileged DDL authority can alter them and remains a trust-root limitation.
Tests23/24 verify actual CLI/no-op attribution and retained original version-event
links, and inject a real audit constraint fault during a new synthetic migration:
DDL/version/audit all roll back, then normal verification recovers. No future
customer-schema upgrade acceptance is inferred from that fault fixture.

## Acceptance

Verify real signed-token/discovery/TLS allow/deny cases; live HTTP/ASGI entry
points with real PostgreSQL; two tenants with repeated identifiers; non-bypass
roles, forged GUC/SET ROLE/ownership/FK denial; sequential/concurrent pool reuse;
current membership revocation; audit tamper/outage; clean/idempotent/drift-rejected
migration and actual installed artifact without test fallback. Run all115P1
regressions and current full contract checks. Retain all failures/limits and
separate security/architecture review before accepting the package. P2 exit
still requires the later packages and actual phase decision.

## ملخص القرار

بدأت P2 بعد اعتماد P1 الحقيقي. تُبنى مؤسسة التطبيق والتحقق الفعلي من OIDC
وقاعدة PostgreSQL بأدوار منفصلة لكل مؤسسة في المختبر، وسياسات صفوف تربط
صلاحية الاتصال بالمؤسسة وسياق المعاملة معًا. لا تكفي قيمة GUC قابلة للتغيير
وحدها لمنح الوصول. تبقى فحوص الحياة معزولة، والهويات والمفاتيح الاصطناعية
داخل الاختبارات، وأدلة التدقيق ذرية ومحمية من تعديل دور التشغيل.
تُراجع الإصدارات والبصمات والتراخيص قبل التثبيت، ولا يُدعى نشر إنتاجي أو
فحص لم يُنفّذ. قبول الحزمة وقرار خروج P2 يظلان منفصلين عن بدء تنفيذها.
