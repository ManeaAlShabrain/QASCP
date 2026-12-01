-- A signed connector identity belongs to one tenant; human identities may remain multi-tenant.
CREATE UNIQUE INDEX connector_identity_one_tenant ON qascp.membership(issuer,subject) WHERE actor_type='connector';
CREATE TABLE qascp.connector_registration (
 tenant_id uuid NOT NULL,connector_id uuid NOT NULL,actor_id uuid NOT NULL,
 active boolean NOT NULL,authorization_version bigint NOT NULL CHECK(authorization_version>0),
 PRIMARY KEY(tenant_id,connector_id),UNIQUE(tenant_id,actor_id),UNIQUE(tenant_id,connector_id,actor_id),
 FOREIGN KEY(tenant_id,actor_id) REFERENCES qascp.membership(tenant_id,actor_id)
);
CREATE TABLE qascp.intake_audit (
 tenant_id uuid NOT NULL REFERENCES qascp.tenant_profile,audit_event_id uuid NOT NULL,
 schema_version text NOT NULL CHECK(schema_version='1.0'),actor_id text NOT NULL CHECK(length(actor_id) BETWEEN 1 AND 256),
 actor_type text NOT NULL CHECK(actor_type IN ('user','workload','connector','system')),
 authorization_version text NOT NULL CHECK(length(authorization_version) BETWEEN 1 AND 128),
 action text NOT NULL CHECK(action IN ('connector.register','observation.accept','observation.replay','observation.conflict','observation.deny','observation.enqueue')),
 resource_type text NOT NULL CHECK(resource_type IN ('connector','observation','outbox_event')),
 resource_id uuid NOT NULL,outcome text NOT NULL CHECK(outcome IN ('succeeded','denied')),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),correlation_id uuid NOT NULL,
 payload_digest text CHECK(payload_digest ~ '^[a-f0-9]{64}$'),
 PRIMARY KEY(tenant_id,audit_event_id),UNIQUE(tenant_id,audit_event_id,correlation_id)
);
CREATE TABLE qascp.external_observation (
 tenant_id uuid NOT NULL,observation_id uuid NOT NULL,connector_id uuid NOT NULL,actor_id uuid NOT NULL,
 source_event_key bytea NOT NULL CHECK(octet_length(source_event_key) BETWEEN 1 AND 1024),
 payload_octets bytea NOT NULL CHECK(octet_length(payload_octets) BETWEEN 1 AND 1048576),
 payload_digest text NOT NULL CHECK(payload_digest ~ '^[a-f0-9]{64}$'),
 normalized_text text NOT NULL CHECK(octet_length(normalized_text) BETWEEN 1 AND 4194304),
 received_at timestamptz NOT NULL CHECK(isfinite(received_at)),
 projection_state text NOT NULL CHECK(projection_state='pending'),
 original_audit_event_id uuid NOT NULL,correlation_id uuid NOT NULL,
 PRIMARY KEY(tenant_id,observation_id),UNIQUE(tenant_id,connector_id,source_event_key),
 UNIQUE(tenant_id,observation_id,payload_digest),
 FOREIGN KEY(tenant_id,connector_id,actor_id) REFERENCES qascp.connector_registration(tenant_id,connector_id,actor_id),
 FOREIGN KEY(tenant_id,original_audit_event_id,correlation_id)
  REFERENCES qascp.intake_audit(tenant_id,audit_event_id,correlation_id) DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE qascp.observation_outbox (
 tenant_id uuid NOT NULL,event_id uuid NOT NULL,observation_id uuid NOT NULL,
 payload_digest text NOT NULL,producer_workload_id text NOT NULL,
 occurred_at timestamptz NOT NULL,correlation_id uuid NOT NULL,
 PRIMARY KEY(tenant_id,event_id),UNIQUE(tenant_id,observation_id),
 FOREIGN KEY(tenant_id,observation_id,payload_digest) REFERENCES qascp.external_observation(tenant_id,observation_id,payload_digest)
);
DO $rls$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['connector_registration','intake_audit','external_observation','observation_outbox'] LOOP
  EXECUTE format('ALTER TABLE qascp.%I OWNER TO qascp_owner',tab);
  EXECUTE format('ALTER TABLE qascp.%I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('ALTER TABLE qascp.%I FORCE ROW LEVEL SECURITY',tab);
  EXECUTE format('REVOKE ALL ON qascp.%I FROM PUBLIC',tab);
  EXECUTE format('CREATE POLICY tenant_boundary ON qascp.%I USING (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid)',tab);
 END LOOP;
END $rls$;
CREATE FUNCTION qascp.lock_connector_registration(t uuid,a uuid,c uuid)
RETURNS TABLE(active boolean,authorization_version bigint) LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $lock$
BEGIN
 RETURN QUERY SELECT r.active,r.authorization_version FROM qascp.connector_registration r
 WHERE r.tenant_id=t AND r.actor_id=a AND r.connector_id=c FOR SHARE OF r;
END $lock$;
ALTER FUNCTION qascp.lock_connector_registration(uuid,uuid,uuid) OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.lock_connector_registration(uuid,uuid,uuid) FROM PUBLIC;
CREATE FUNCTION qascp.capture_external_observation() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,pg_temp AS $capture$
DECLARE event uuid:=gen_random_uuid();
BEGIN
 INSERT INTO qascp.observation_outbox VALUES(NEW.tenant_id,event,NEW.observation_id,NEW.payload_digest,
  'db:'||session_user,NEW.received_at,NEW.correlation_id);
 INSERT INTO qascp.intake_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,authorization_version,
  action,resource_type,resource_id,outcome,correlation_id,payload_digest)
 VALUES(NEW.tenant_id,gen_random_uuid(),'1.0','db:'||session_user,'workload','connector-intake-policy-0.1',
  'observation.enqueue','outbox_event',event,'succeeded',NEW.correlation_id,NEW.payload_digest);
 RETURN NEW;
END $capture$;
ALTER FUNCTION qascp.capture_external_observation() OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.capture_external_observation() FROM PUBLIC;
CREATE TRIGGER capture_external_observation AFTER INSERT ON qascp.external_observation
 FOR EACH ROW EXECUTE FUNCTION qascp.capture_external_observation();
CREATE VIEW qascp.observation_outbox_document WITH(security_invoker=true) AS
 SELECT tenant_id,event_id,jsonb_build_object('schema_version','1.0','event_id',event_id,
 'event_type','observation.received','tenant_id',tenant_id,'producer_workload_id',producer_workload_id,
 'authorization_version','connector-intake-policy-0.1','aggregate_type','observation','aggregate_id',observation_id,
 'aggregate_version',1,'payload_reference','urn:qascp:observation:'||observation_id::text,
 'payload_digest',payload_digest,'occurred_at',to_char(occurred_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
 'correlation_id',correlation_id) AS document FROM qascp.observation_outbox;
ALTER VIEW qascp.observation_outbox_document OWNER TO qascp_owner;
REVOKE ALL ON qascp.observation_outbox_document FROM PUBLIC;
DO $grant$ DECLARE item record; BEGIN
 FOR item IN SELECT login_name,tenant_id FROM qascp_meta.role_tenant LOOP
  IF item.login_name::text<>'qascp_t_'||replace(item.tenant_id::text,'-','') THEN RAISE EXCEPTION 'Invalid tenant role binding'; END IF;
  EXECUTE format('GRANT SELECT ON qascp.connector_registration,qascp.observation_outbox_document TO %I',item.login_name);
  EXECUTE format('GRANT SELECT,INSERT ON qascp.external_observation,qascp.observation_outbox TO %I',item.login_name);
  EXECUTE format('GRANT INSERT ON qascp.intake_audit TO %I',item.login_name);
  EXECUTE format('GRANT EXECUTE ON FUNCTION qascp.lock_connector_registration(uuid,uuid,uuid) TO %I',item.login_name);
 END LOOP;
END $grant$;
