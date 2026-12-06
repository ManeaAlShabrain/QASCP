# ADR-P2-011 - BANK-01 core scenario and controlled crash verification

Proposed internal P2 verification candidate2026-12-06. Base merged59/main
d973abb511bc403a08f409225e10ed9791d196c6. V2-P2-03/04/05,
PRD-01/02/08/10, GOV-001..004, SEC-001..005, ENG-001..003,
P2-V01/02. Original synthetic QASCP scenario, tests and evidence format; no new
external implementation, dependency, licence, product API or data model.

## Decision

Verify one connected BANK-01 core scenario through the installed0.9.0 artifact,
actual TLS PostgreSQL, MFA-human/registered-connector HTTPS entry points and
controlled projector console CLI. Two isolated synthetic tenants use identical
display aliases and source-record/event keys while retaining distinct canonical
resources, connectors, observations, claims, notification IDs, receipts and audit.
Each scenario creates an application asset, database asset and service identity,
explicit manual runs_as/accesses-entitlement claims, an unresolved observation,
complete human resolution, canonical event and declared-confidence observed_on
projection. The graph must expose exactly the authorized connected facts and
trace original octet digest to actual user/connector/workload audit records.
No finding, case, compromise conclusion, original-evidence verification or
calibrated risk score is inferred from the declared entitlement.

Test actual process/acknowledgment boundaries of the controlled T3 path: pause
the real SQL audit insert after uncommitted projection work, kill only the
test's own installed projector process, release the blocker and verify complete
rollback before retry. Separately close the child's stdout read pipe so the
CLI loses its acknowledgment after actual database commit; durable processed
effects must remain and retry must return a duplicate linked to the processed
receipt. Test-only triggers/configuration are outside runtime and always removed.
No runtime fault flag, simulated receipt or mocked commit replaces execution.
T1/T2 process-crash coverage is not claimed by these T3 cases.

## Evidence and compatibility

Only successful completed assertion groups enter a machine-readable report.
The report separately lists missing/uncompleted cases and explicit scope gaps;
it is not a phase decision or independent review. Bind it to actual tested
GITHUB_SHA, installed distribution version and wheel SHA256; the CI evidence
verifier requires all six groups and the exact already-tested0.9.0 wheel.
Preserve the report with wheel, SBOMs and scans. Failed unit/integration commands,
missing evidence or report mismatch still fail the required gate. A report cannot
override failed unittest execution, cleanup failure or missing review authority.

Runtime source, package version, migrations001..009, frozen contracts,
dependencies and image inputs remain byte-identical. This candidate strengthens
verification of the prior artifact, not a new runtime feature or version.
CI gains an additive report check/upload path; existing checks/timeouts remain.
Earlier-stage regressions and current-source cumulative supported verification
remain required after this validation change.

This is bounded BANK-01 core evidence under the current manual declaration and
controlled projection profile. BA08 versioned connector import/correction paths,
BA09 generation rebuild, BA11 bilingual command center, broader crash/recovery,
retention/reconciliation, P3 broker resilience and full package/phase acceptance
remain pending. Four separate current-source reviews and owner decisions are
not supplied by this implementing session. MGRAPH-001/INTAKE-001 retain their
separate re-review states. No customer/enterprise/production/regulatory/rights
acceptance or later-phase authority is asserted.
