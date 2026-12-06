ALTER TABLE qascp.resource_registry DROP CONSTRAINT resource_registry_resource_kind_check;
ALTER TABLE qascp.resource_registry ADD CONSTRAINT resource_registry_resource_kind_check
 CHECK(resource_kind IN ('asset','identity','event'));
ALTER TABLE qascp.observation_resolution ADD CONSTRAINT resolution_event_reference
 UNIQUE(tenant_id,observation_id,resolution_id,connector_id,observation_digest);

CREATE TABLE qascp.event_audit (
 tenant_id uuid NOT NULL REFERENCES qascp.tenant_profile,audit_event_id uuid NOT NULL,
 schema_version text NOT NULL CHECK(schema_version='1.0'),actor_id text NOT NULL CHECK(length(actor_id) BETWEEN 1 AND 256),
 actor_type text NOT NULL CHECK(actor_type IN ('user','workload','connector','system')),
 authorization_version text NOT NULL CHECK(length(authorization_version) BETWEEN 1 AND 128),
 action text NOT NULL CHECK(action IN ('event.materialize','event.read','event.enqueue')),
 resource_type text NOT NULL CHECK(resource_type IN ('observation','outbox_event')),
 resource_id uuid NOT NULL,outcome text NOT NULL CHECK(outcome IN ('succeeded','denied')),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),correlation_id uuid NOT NULL,
 payload_digest text CHECK(payload_digest ~ '^[a-f0-9]{64}$'),PRIMARY KEY(tenant_id,audit_event_id),
 UNIQUE(tenant_id,audit_event_id,correlation_id)
);
CREATE TABLE qascp.event_record (
 tenant_id uuid NOT NULL,resource_id uuid NOT NULL,resource_kind text NOT NULL DEFAULT 'event' CHECK(resource_kind='event'),
 observation_id uuid NOT NULL,resolution_id uuid NOT NULL,connector_id uuid NOT NULL,canonical_source_id uuid NOT NULL,
 observation_digest text NOT NULL CHECK(observation_digest ~ '^[a-f0-9]{64}$'),
 event_type text NOT NULL CHECK(event_type ~ '^[a-z][a-z0-9_.-]{1,127}$'),
 observed_at_text text NOT NULL CHECK(length(observed_at_text) BETWEEN 1 AND 1048576),
 human_audit_event_id uuid NOT NULL,correlation_id uuid NOT NULL,outbox_event_id uuid NOT NULL,
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,resource_id),UNIQUE(tenant_id,observation_id),UNIQUE(tenant_id,resource_id,observation_digest),
 FOREIGN KEY(tenant_id,resource_id,resource_kind) REFERENCES qascp.resource_registry(tenant_id,resource_id,resource_kind)
  DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(tenant_id,observation_id,resolution_id,connector_id,observation_digest)
  REFERENCES qascp.observation_resolution(tenant_id,observation_id,resolution_id,connector_id,observation_digest),
 FOREIGN KEY(tenant_id,connector_id,canonical_source_id)
  REFERENCES qascp.connector_resolution_scope(tenant_id,connector_id,canonical_source_id),
 FOREIGN KEY(tenant_id,human_audit_event_id,correlation_id)
  REFERENCES qascp.event_audit(tenant_id,audit_event_id,correlation_id) DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE qascp.event_outbox (
 tenant_id uuid NOT NULL,event_id uuid NOT NULL,resource_id uuid NOT NULL,payload_digest text NOT NULL,
 producer_workload_id text NOT NULL,occurred_at timestamptz NOT NULL,correlation_id uuid NOT NULL,
 PRIMARY KEY(tenant_id,event_id),UNIQUE(tenant_id,resource_id),UNIQUE(tenant_id,event_id,resource_id,payload_digest),
 FOREIGN KEY(tenant_id,resource_id,payload_digest) REFERENCES qascp.event_record(tenant_id,resource_id,observation_digest)
);
ALTER TABLE qascp.event_record ADD CONSTRAINT required_event_outbox
 FOREIGN KEY(tenant_id,outbox_event_id,resource_id,observation_digest)
 REFERENCES qascp.event_outbox(tenant_id,event_id,resource_id,payload_digest) DEFERRABLE INITIALLY DEFERRED;

DO $rls$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['event_audit','event_record','event_outbox'] LOOP
  EXECUTE format('ALTER TABLE qascp.%I OWNER TO qascp_owner',tab);
  EXECUTE format('ALTER TABLE qascp.%I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('ALTER TABLE qascp.%I FORCE ROW LEVEL SECURITY',tab);
  EXECUTE format('REVOKE ALL ON qascp.%I FROM PUBLIC',tab);
  EXECUTE format('CREATE POLICY tenant_boundary ON qascp.%I USING (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid)',tab);
 END LOOP;
END $rls$;

CREATE FUNCTION qascp.event_ownership() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $ownership$
DECLARE t uuid; r uuid; k text; v bigint; e integer; a integer; i integer; b integer;
BEGIN
 IF TG_OP='DELETE' THEN t=OLD.tenant_id;r=OLD.resource_id; ELSE t=NEW.tenant_id;r=NEW.resource_id; END IF;
 SELECT resource_kind,version INTO k,v FROM qascp.resource_registry WHERE tenant_id=t AND resource_id=r;
 SELECT count(*) INTO e FROM qascp.event_record WHERE tenant_id=t AND resource_id=r;
 IF k='event' OR e<>0 THEN
  SELECT count(*) INTO a FROM qascp.asset_record WHERE tenant_id=t AND resource_id=r;
  SELECT count(*) INTO i FROM qascp.identity_record WHERE tenant_id=t AND resource_id=r;
  SELECT count(*) INTO b FROM qascp.source_binding WHERE tenant_id=t AND resource_id=r;
  IF k IS DISTINCT FROM 'event' OR v<>1 OR e<>1 OR a+i+b<>0 THEN
   RAISE EXCEPTION 'Incomplete event ownership' USING ERRCODE='23514';
  END IF;
 END IF;
 RETURN NULL;
END $ownership$;
ALTER FUNCTION qascp.event_ownership() OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.event_ownership() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER complete_event_registry AFTER INSERT OR UPDATE OR DELETE ON qascp.resource_registry
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION qascp.event_ownership();
CREATE CONSTRAINT TRIGGER complete_event_domain AFTER INSERT OR UPDATE OR DELETE ON qascp.event_record
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION qascp.event_ownership();

CREATE FUNCTION qascp.capture_event_record() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,pg_temp AS $capture$
BEGIN
 INSERT INTO qascp.event_outbox VALUES(NEW.tenant_id,NEW.outbox_event_id,NEW.resource_id,NEW.observation_digest,
  'db:'||session_user,NEW.recorded_at,NEW.correlation_id);
 INSERT INTO qascp.event_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,authorization_version,
  action,resource_type,resource_id,outcome,correlation_id,payload_digest)
 VALUES(NEW.tenant_id,gen_random_uuid(),'1.0','db:'||session_user,'workload','event-capture-policy-0.1',
  'event.enqueue','outbox_event',NEW.outbox_event_id,'succeeded',NEW.correlation_id,NEW.observation_digest);
 RETURN NEW;
END $capture$;
ALTER FUNCTION qascp.capture_event_record() OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.capture_event_record() FROM PUBLIC;
CREATE TRIGGER capture_event_record AFTER INSERT ON qascp.event_record
 FOR EACH ROW EXECUTE FUNCTION qascp.capture_event_record();
CREATE VIEW qascp.event_outbox_document WITH(security_invoker=true) AS
 SELECT tenant_id,event_id,jsonb_build_object('schema_version','1.0','event_id',event_id,
 'event_type','event.materialized','tenant_id',tenant_id,'producer_workload_id',producer_workload_id,
 'authorization_version','event-capture-policy-0.1','aggregate_type','event','aggregate_id',resource_id,
 'aggregate_version',1,'payload_reference','urn:qascp:event:'||resource_id::text,'payload_digest',payload_digest,
 'occurred_at',to_char(occurred_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
 'correlation_id',correlation_id) AS document FROM qascp.event_outbox;
ALTER VIEW qascp.event_outbox_document OWNER TO qascp_owner;
REVOKE ALL ON qascp.event_outbox_document FROM PUBLIC;
DO $grants$ DECLARE item record; BEGIN
 FOR item IN SELECT login_name,tenant_id FROM qascp_meta.role_tenant LOOP
  IF item.login_name::text<>'qascp_t_'||replace(item.tenant_id::text,'-','') THEN RAISE EXCEPTION 'Invalid tenant role'; END IF;
  EXECUTE format('GRANT SELECT,INSERT ON qascp.event_record,qascp.event_outbox TO %I',item.login_name);
  EXECUTE format('GRANT SELECT ON qascp.event_outbox_document TO %I',item.login_name);
  EXECUTE format('GRANT INSERT ON qascp.event_audit TO %I',item.login_name);
 END LOOP;
END $grants$;
