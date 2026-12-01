-- Original QASCP manual producer capture; no delivery state or historical backfill.
ALTER TABLE qascp.graph_manual_observation ADD CONSTRAINT graph_observation_outbox_reference
 UNIQUE(tenant_id,observation_id,payload_digest,first_audit_event_id);
ALTER TABLE qascp.graph_claim ADD CONSTRAINT graph_claim_outbox_reference
 UNIQUE(tenant_id,claim_id,observation_id);
ALTER TABLE qascp.graph_audit ADD CONSTRAINT graph_audit_outbox_correlation
 UNIQUE(tenant_id,audit_event_id,correlation_id);

CREATE TABLE qascp.outbox_event (
 tenant_id uuid NOT NULL,event_id uuid NOT NULL,
 schema_version text NOT NULL CHECK(schema_version='1.0'),
 event_type text NOT NULL CHECK(event_type='graph.manual.asserted'),
 producer_workload_id text NOT NULL CHECK(length(producer_workload_id) BETWEEN 1 AND 256),
 authorization_version text NOT NULL CHECK(authorization_version='manual-outbox-policy-0.1'),
 aggregate_type text NOT NULL CHECK(aggregate_type='graph_claim'),
 aggregate_id uuid NOT NULL,aggregate_version bigint NOT NULL CHECK(aggregate_version=1),
 observation_id uuid NOT NULL,
 payload_reference text GENERATED ALWAYS AS ('urn:qascp:manual-observation:'||observation_id::text) STORED,
 payload_digest text NOT NULL CHECK(payload_digest ~ '^[a-f0-9]{64}$'),
 occurred_at timestamptz NOT NULL CHECK(isfinite(occurred_at)),
 correlation_id uuid NOT NULL,original_audit_event_id uuid NOT NULL,
 PRIMARY KEY(tenant_id,event_id),UNIQUE(tenant_id,aggregate_id),
 FOREIGN KEY(tenant_id,aggregate_id,observation_id)
  REFERENCES qascp.graph_claim(tenant_id,claim_id,observation_id),
 FOREIGN KEY(tenant_id,observation_id,payload_digest,original_audit_event_id)
  REFERENCES qascp.graph_manual_observation(tenant_id,observation_id,payload_digest,first_audit_event_id),
 FOREIGN KEY(tenant_id,original_audit_event_id,correlation_id)
  REFERENCES qascp.graph_audit(tenant_id,audit_event_id,correlation_id) DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE qascp.outbox_audit (
 tenant_id uuid NOT NULL,audit_event_id uuid NOT NULL,
 schema_version text NOT NULL CHECK(schema_version='1.0'),
 actor_id text NOT NULL CHECK(length(actor_id) BETWEEN 1 AND 256),
 actor_type text NOT NULL CHECK(actor_type='workload'),
 authorization_version text NOT NULL CHECK(authorization_version='manual-outbox-policy-0.1'),
 action text NOT NULL CHECK(action='outbox.enqueue'),
 resource_type text NOT NULL CHECK(resource_type='outbox_event'),resource_id uuid NOT NULL,
 outcome text NOT NULL CHECK(outcome='succeeded'),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),correlation_id uuid NOT NULL,
 PRIMARY KEY(tenant_id,audit_event_id),UNIQUE(tenant_id,resource_id),
 FOREIGN KEY(tenant_id,resource_id) REFERENCES qascp.outbox_event(tenant_id,event_id)
);
DO $boundary$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['outbox_event','outbox_audit'] LOOP
  EXECUTE format('ALTER TABLE qascp.%I OWNER TO qascp_owner',tab);
  EXECUTE format('ALTER TABLE qascp.%I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('ALTER TABLE qascp.%I FORCE ROW LEVEL SECURITY',tab);
  EXECUTE format('REVOKE ALL ON qascp.%I FROM PUBLIC',tab);
  EXECUTE format('CREATE POLICY tenant_boundary ON qascp.%I USING (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid)',tab);
 END LOOP;
END $boundary$;

CREATE FUNCTION qascp.capture_manual_outbox() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,pg_temp AS $capture$
DECLARE observation record; correlation uuid;
BEGIN
 SELECT payload_digest,recorded_at,first_audit_event_id INTO STRICT observation
 FROM qascp.graph_manual_observation
 WHERE tenant_id=NEW.tenant_id AND observation_id=NEW.observation_id AND source_id=NEW.provenance_source_id;
 correlation:=NULLIF(current_setting('qascp.snapshot_correlation',true),'')::uuid;
 IF correlation IS NULL THEN
  RAISE EXCEPTION 'Missing outbox correlation' USING ERRCODE='23514';
 END IF;
 INSERT INTO qascp.outbox_event(tenant_id,event_id,schema_version,event_type,producer_workload_id,
  authorization_version,aggregate_type,aggregate_id,aggregate_version,observation_id,
  payload_digest,occurred_at,correlation_id,original_audit_event_id)
 VALUES(NEW.tenant_id,gen_random_uuid(),'1.0','graph.manual.asserted','db:'||session_user,
  'manual-outbox-policy-0.1','graph_claim',NEW.claim_id,1,NEW.observation_id,
  observation.payload_digest,observation.recorded_at,correlation,observation.first_audit_event_id);
 RETURN NEW;
END $capture$;
ALTER FUNCTION qascp.capture_manual_outbox() OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.capture_manual_outbox() FROM PUBLIC;
CREATE TRIGGER capture_manual_outbox AFTER INSERT ON qascp.graph_claim
 FOR EACH ROW EXECUTE FUNCTION qascp.capture_manual_outbox();

CREATE FUNCTION qascp.audit_outbox_enqueue() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,pg_temp AS $audit$
BEGIN
 INSERT INTO qascp.outbox_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,
  authorization_version,action,resource_type,resource_id,outcome,correlation_id)
 VALUES(NEW.tenant_id,gen_random_uuid(),'1.0','db:'||session_user,'workload',
  'manual-outbox-policy-0.1','outbox.enqueue','outbox_event',NEW.event_id,'succeeded',NEW.correlation_id);
 RETURN NEW;
END $audit$;
ALTER FUNCTION qascp.audit_outbox_enqueue() OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.audit_outbox_enqueue() FROM PUBLIC;
CREATE TRIGGER audit_outbox_enqueue AFTER INSERT ON qascp.outbox_event
 FOR EACH ROW EXECUTE FUNCTION qascp.audit_outbox_enqueue();

CREATE VIEW qascp.outbox_document WITH(security_invoker=true) AS
 SELECT tenant_id,event_id,jsonb_build_object(
  'schema_version',schema_version,'event_id',event_id,'event_type',event_type,'tenant_id',tenant_id,
  'producer_workload_id',producer_workload_id,'authorization_version',authorization_version,
  'aggregate_type',aggregate_type,'aggregate_id',aggregate_id,'aggregate_version',aggregate_version,
  'payload_reference',payload_reference,'payload_digest',payload_digest,
  'occurred_at',to_char(occurred_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
  'correlation_id',correlation_id) AS document FROM qascp.outbox_event;
ALTER VIEW qascp.outbox_document OWNER TO qascp_owner;
REVOKE ALL ON qascp.outbox_document FROM PUBLIC;
DO $grants$ DECLARE item record; BEGIN
 FOR item IN SELECT login_name,tenant_id FROM qascp_meta.role_tenant LOOP
  IF item.login_name::text<>'qascp_t_'||replace(item.tenant_id::text,'-','') THEN
   RAISE EXCEPTION 'Invalid tenant role binding';
  END IF;
  EXECUTE format('GRANT SELECT,INSERT ON qascp.outbox_event TO %I',item.login_name);
  EXECUTE format('GRANT SELECT ON qascp.outbox_document TO %I',item.login_name);
  EXECUTE format('GRANT INSERT ON qascp.outbox_audit TO %I',item.login_name);
 END LOOP;
END $grants$;
