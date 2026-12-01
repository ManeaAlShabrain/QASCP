CREATE TABLE qascp.graph_audit (
 tenant_id uuid NOT NULL REFERENCES qascp.tenant_profile,audit_event_id uuid NOT NULL,
 schema_version text NOT NULL CHECK(schema_version='1.0'),actor_id text NOT NULL CHECK(length(actor_id) BETWEEN 1 AND 256),
 actor_type text NOT NULL CHECK(actor_type IN ('user','workload','connector','system')),
 authorization_version text NOT NULL CHECK(length(authorization_version) BETWEEN 1 AND 128),
 action text NOT NULL CHECK(action IN ('graph.manual.assert','graph.neighborhood.read','graph.authorize')),
 resource_type text NOT NULL CHECK(resource_type IN ('graph_claim','graph_node','graph_source','membership')),
 resource_id text NOT NULL CHECK(length(resource_id) BETWEEN 1 AND 256),outcome text NOT NULL CHECK(outcome IN ('succeeded','denied')),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),correlation_id uuid NOT NULL,
 reason_code text,input_version text,payload_digest text CHECK(payload_digest ~ '^[a-f0-9]{64}$'),
 PRIMARY KEY(tenant_id,audit_event_id)
);
CREATE TABLE qascp.graph_manual_observation (
 tenant_id uuid NOT NULL,observation_id uuid NOT NULL,source_id uuid NOT NULL,actor_id uuid NOT NULL,
 source_claim_id text NOT NULL CHECK(source_claim_id ~ '^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,255}$'),
 observed_at timestamptz NOT NULL,recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 payload_digest text NOT NULL CHECK(payload_digest ~ '^[a-f0-9]{64}$'),
 payload_octets bytea NOT NULL CHECK(octet_length(payload_octets) BETWEEN 1 AND 16384),
 first_audit_event_id uuid NOT NULL,PRIMARY KEY(tenant_id,observation_id),
 UNIQUE(tenant_id,source_id,source_claim_id),UNIQUE(tenant_id,source_id,observation_id,recorded_at),
 FOREIGN KEY(tenant_id,source_id) REFERENCES qascp.inventory_source,
 FOREIGN KEY(tenant_id,actor_id) REFERENCES qascp.membership(tenant_id,actor_id),
 FOREIGN KEY(tenant_id,first_audit_event_id) REFERENCES qascp.graph_audit(tenant_id,audit_event_id) DEFERRABLE INITIALLY DEFERRED,
 CHECK(observed_at<=recorded_at)
);
CREATE TABLE qascp.graph_claim (
 tenant_id uuid NOT NULL,claim_id uuid NOT NULL,provenance_source_id uuid NOT NULL,observation_id uuid NOT NULL,
 source_id uuid NOT NULL,source_kind text NOT NULL,target_id uuid NOT NULL,target_kind text NOT NULL,
 relation text NOT NULL,qualifier text,confidence double precision NOT NULL CHECK(confidence>=0 AND confidence<=1),
 valid_from timestamptz NOT NULL,valid_to timestamptz,recorded_at timestamptz NOT NULL,
 PRIMARY KEY(tenant_id,claim_id),UNIQUE(tenant_id,observation_id),
 FOREIGN KEY(tenant_id,provenance_source_id,observation_id,recorded_at)
  REFERENCES qascp.graph_manual_observation(tenant_id,source_id,observation_id,recorded_at),
 FOREIGN KEY(tenant_id,source_id,source_kind) REFERENCES qascp.resource_registry(tenant_id,resource_id,resource_kind),
 FOREIGN KEY(tenant_id,target_id,target_kind) REFERENCES qascp.resource_registry(tenant_id,resource_id,resource_kind),
 CHECK(valid_to IS NULL OR valid_to>valid_from),
 CHECK(((relation='runs_as' AND source_kind='asset' AND target_kind='identity' AND qualifier IS NULL)
  OR (relation='owns' AND source_kind='identity' AND target_kind='asset' AND qualifier IS NULL)
  OR (relation='accesses' AND source_kind='identity' AND target_kind='asset' AND qualifier IN ('entitlement','observed_use'))) IS TRUE)
);
CREATE INDEX graph_claim_source ON qascp.graph_claim(tenant_id,source_id,claim_id);
CREATE INDEX graph_claim_target ON qascp.graph_claim(tenant_id,target_id,claim_id);
CREATE TABLE qascp.graph_state (
 tenant_id uuid PRIMARY KEY REFERENCES qascp.tenant_profile,generation_id uuid NOT NULL,
 commit_position bigint NOT NULL CHECK(commit_position>=0),last_audit_event_id uuid NOT NULL,
 FOREIGN KEY(tenant_id,last_audit_event_id) REFERENCES qascp.graph_audit(tenant_id,audit_event_id) DEFERRABLE INITIALLY DEFERRED
);
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['graph_audit','graph_manual_observation','graph_claim','graph_state'] LOOP
  EXECUTE format('ALTER TABLE qascp.%I OWNER TO qascp_owner',tab);
  EXECUTE format('ALTER TABLE qascp.%I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('ALTER TABLE qascp.%I FORCE ROW LEVEL SECURITY',tab);
  EXECUTE format('REVOKE ALL ON qascp.%I FROM PUBLIC',tab);
  EXECUTE format('CREATE POLICY tenant_boundary ON qascp.%I USING (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid)',tab);
 END LOOP;
END $$;
CREATE FUNCTION qascp.graph_state_progress() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,pg_temp AS $$ BEGIN
 IF NEW.tenant_id<>OLD.tenant_id OR NEW.generation_id<>OLD.generation_id OR NEW.commit_position<>OLD.commit_position+1 THEN
  RAISE EXCEPTION 'Invalid graph position transition' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
ALTER FUNCTION qascp.graph_state_progress() OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.graph_state_progress() FROM PUBLIC;
CREATE TRIGGER graph_state_progress BEFORE UPDATE ON qascp.graph_state FOR EACH ROW EXECUTE FUNCTION qascp.graph_state_progress();
CREATE TRIGGER invalidate_graph_claim AFTER UPDATE OR DELETE ON qascp.graph_claim FOR EACH ROW EXECUTE FUNCTION qascp.graph_snapshot_invalidate();
CREATE TRIGGER invalidate_graph_observation AFTER UPDATE OR DELETE ON qascp.graph_manual_observation FOR EACH ROW EXECUTE FUNCTION qascp.graph_snapshot_invalidate();
CREATE TRIGGER invalidate_graph_generation AFTER DELETE ON qascp.graph_state FOR EACH ROW EXECUTE FUNCTION qascp.graph_snapshot_invalidate();
DO $$ DECLARE item record; BEGIN
 FOR item IN SELECT login_name,tenant_id FROM qascp_meta.role_tenant LOOP
  IF item.login_name::text<>'qascp_t_'||replace(item.tenant_id::text,'-','') THEN RAISE EXCEPTION 'Invalid tenant role binding'; END IF;
  EXECUTE format('GRANT SELECT,INSERT ON qascp.graph_manual_observation,qascp.graph_claim TO %I',item.login_name);
  EXECUTE format('GRANT SELECT,INSERT,UPDATE ON qascp.graph_state TO %I',item.login_name);
  EXECUTE format('GRANT INSERT ON qascp.graph_audit TO %I',item.login_name);
 END LOOP;
END $$;
