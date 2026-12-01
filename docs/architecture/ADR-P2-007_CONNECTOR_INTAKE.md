# ADR-P2-007 — Registered connector observation intake

Proposed internal P2 candidate. Base: merged55/dd2671d35a020edbf938295c1d72a9160274e470.
Scope: V2-P2-04, PRD-02/08/10, GOV-001..004, SEC-001..005,
ENG-001..003, P2-V01/02. This is original QASCP design using the preserved
observation1.0, normalized-observation1.0, trusted-context1.0, audit1.0,
outbox1.0 and selected OpenAPI0.2 Receipt/Error contracts. No external code,
design, dependency or license is adopted.

Subsequent image scanning reported an unrated CVE in existing base-image
BusyBox components. Official Alpine download-only discovery and APKBUILD
identify1.37.0-r32 as the security revision. The same existing GPL-2.0-only
component family is updated with actual frozen hashes and APK signature checks;
the original [usage/source notice](../../ci/notices/BusyBox.NOTICE) records
provenance and preserves the separate redistribution/rights boundary. No
external implementation source or patch is copied. Details and prior report
scope are retained in the verification record and image input receipt.

## Identity and binding

The offline connector-register operator creates a dedicated connector
membership and registration, or changes its active flag with an expected
version. It never promotes a user/workload principal or changes an existing
issuer/subject/connector binding. Administrative changes require their
workload audit in the same transaction.
An additional database uniqueness rule on connector issuer/subject prevents
the same signed connector identity being assigned to a second tenant. It does
not change human multi-tenant membership. A prior database containing duplicate
connector identities must undergo authorized identity reconciliation before006;
the migration fails atomically rather than deleting or merging those records.
Locks follow the order of authority: membership first, registration second, both at
intake and at operator mutation. Revocation cannot overtake an authorized
transaction; every later attempt/replay checks current authority.

POST /api/v2/observations uses a distinct signed connector credential profile.
Common issuer/audience/signature/key/header/expiry/budget checks remain. The
connector profile permits non-MFA workload tokens only at this route; actual
server membership must be active, type connector, observations:write, and
bound to exactly the selected tenant and submitted connector. Token roles and
tenant/connector claims never grant authority. Existing user routes retain
their MFA requirement. Connector credentials have no user-API promotion.

## T1 transaction

The strict UTF-8 JSON schema is validated before intake. Identity transfer
encoding and bounded decoded chunked bodies are supported; unsupported content
encodings are rejected. Entity SHA-256 is computed over actual received bytes
before JSON decoding, without normalization. The server creates the trusted
context, timestamps and normalizer version. Source keys are compared by exact
decoded Unicode scalar UTF-8 bytes, preserving NUL and spelling without database
text coercion. Normalized JSON is escaped TEXT so valid escaped NUL does not
become a PostgreSQL JSONB failure. Raw body storage is BYTEA, maximum1MiB.

One transaction commits raw/normalized observation, original connector audit,
outbox notification and actual database workload enqueue audit. Failure of
either audit or event capture rolls everything back. Identical replay returns
the original ID/arrival/digest and a distinct replay-access audit, without a
second acceptance/event. Changed octets at the same tenant/connector/key return
409 and a conflict audit after reauthorization. A per-registration advisory
transaction lock serializes duplicate/capacity checks. The internal synthetic
profile bounds retained intake to100 observations per connector; new work at
capacity returns429 while original replays remain valid. This engineering cap
is not an approved operational throughput/retention target.

Resource source IDs and correction references are retained unresolved inside
that registration's namespace; accepting them does not resolve other tenants,
project graph edges, certify source completeness or create identities. The
receipt truthfully remains pending. Optional original-evidence claims are
recorded as unavailable because this profile has no retrieval adapter. No
caller URL/reference is dereferenced, and no evidence is labeled verified.

## Storage and limits

Migration006 is additive;001..005 remain byte-identical. Same-tenant composite
FKs bind registration, actor, observation digest, original audit/correlation and
outbox. FORCE RLS binds both actual login tenant and transaction selector. Only
restricted invoker reads/inserts and the existing definer lock pattern are
granted to runtime; audit is INSERT-only, domain/outbox immutable. Metadata
administration has no tenant-table permission. Private tenant SQL credentials,
the application process and DBA retain the existing trusted boundary.

The first supported upgrade is nonempty005 to006. Existing memberships and
manual observations/events must be preserved, with no automatic user grants or
fabricated external events. Fresh provisioning receives matching SQL grants.
Tests must use installed HTTPS/OIDC/TLS PostgreSQL, two actual synthetic tenants,
non-MFA connector tokens plus user-route rejection, revocation/replay,
concurrency, exact octets including chunked transfer, schema/Unicode/body errors,
quota and audit/capture failures, role/RLS/FK boundaries and real upgrade.

Dispatch/ack leases, consumer effects/receipts, correction resolution,
source-to-canonical mapping, retention/reconciliation and BANK-01 remain pending.
Broker resilience is P3 and is not started. No dispatcher stub, fake graph
projection or production action is included. Separate source-bound reviews,
owner acceptance, P2 exit and later human/regulatory gates remain pending.
