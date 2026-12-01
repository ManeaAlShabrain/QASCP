# ADR-P2-004 - PostgreSQL snapshot storage boundary

2026-12-01. V2-P2-03; PRD-01/06/10; SEC-001..005; ENG-001..003;
GOV-001..004; P2-V01/02. Internal synthetic development candidate only.

Implement durable snapshot storage as a trusted internal repository before a
public graph route. The caller owns an explicit transaction and must commit it
before returning success or an audited unavailable result. No transaction is
retained between pages. The immutable typed snapshot is encoded in an original
bounded internal JSON format; it is not an external graph contract.

Migration003 adds forced-RLS snapshot and append-only audit tables. Runtime
receives SELECT/INSERT/DELETE on snapshots and INSERT-only audit access, without
snapshot UPDATE or audit SELECT/UPDATE/DELETE/TRUNCATE. Tenant roles remain bound
to server-configured tenants; same-tenant membership FKs prevent foreign owners.
The insert trigger checks active human graph:read membership; no existing person
is granted graph permissions. New and existing runtime roles get matching grants.

The database serializes admissions with a tenant-specific transaction advisory
lock, removes expired entries and enforces20 live snapshots per tenant across
principals and processes. Expiry is at most300s from the immutable cutoff.
Mutations append an attributable database-workload audit event atomically.
Required audit failure aborts the mutation. Explicit repository reads append
succeeded/denied workload audit in their transaction; an unavailable read returns
None so its caller can commit the denial before rendering an error. Audit never
claims a database workload is an authenticated human. Automatic invalidations
use a fresh DB-generated correlation when their caller has no storage correlation.

Changes to membership invalidate that principal's snapshots; source ACL changes
invalidate its affected principal; inventory/source/binding/domain changes
conservatively invalidate all snapshots of that tenant. These database triggers
participate in the originating mutation, including its rollback. They do not
create observations or graph facts. The repository's current-policy scope still
MUST be freshly derived by a trusted adapter, never from cursor/public claims.
Materialization must lock current policy/resource/provenance before admission;
the snapshot advisory lock follows those locks. A future adapter must prove this
ordering and authorization at the real HTTPS/DB boundary.

Storage accepts at most16MiB of UTF-8 serialized payload with the core's existing
node/claim limits. SQL independently bounds JSON text and arrays. These are
engineering limits, not measured service targets. A SQL JSON-text expansion can
reject a near-limit compact encoding. No new dependency/source/license or public
contract is adopted. Original001/002 migration bytes remain unchanged.

This boundary is not a graph producer, observation provenance verifier, policy
service or mounted API. Persistent snapshots do not make process-local cursor
keys survive restart or provide shared-worker key distribution. SQL credentials,
offline DBA/migrator and the application process remain trusted; stolen tenant
credentials can fabricate same-tenant storage/audit. Enterprise retention,
key governance and production acceptance remain pending. PostgreSQL installed
integration/upgrade/quota/rollback tests must actually pass before acceptance;
writing these tests does not establish a passing result.

Alternatives considered: extending process-local quotas cannot enforce a
deployment-wide limit; mounting an empty graph without a producer would misstate
capability. This change supplies storage only. No P2 exit or P3 work is authorized.
