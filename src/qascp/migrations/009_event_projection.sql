ALTER TABLE qascp.graph_audit DROP CONSTRAINT graph_audit_action_check;
ALTER TABLE qascp.graph_audit ADD CONSTRAINT graph_audit_action_check CHECK(action IN
 ('graph.manual.assert','graph.neighborhood.read','graph.authorize','graph.event.project','graph.projection.authorize'));
CREATE TABLE qascp.projector_grant (
 tenant_id uuid NOT NULL,connector_id uuid NOT NULL,canonical_source_id uuid NOT NULL,principal_login name NOT NULL,
 active boolean NOT NULL,version bigint NOT NULL CHECK(version BETWEEN 1 AND 2147483647),
 PRIMARY KEY(tenant_id,connector_id),
 FOREIGN KEY(tenant_id,connector_id,canonical_source_id) REFERENCES qascp.connector_resolution_scope(tenant_id,connector_id,canonical_source_id),
 CHECK(principal_login::text='qascp_t_'||replace(tenant_id::text,'-',''))
);
CREATE TABLE qascp.projection_receipt (
 tenant_id uuid NOT NULL,receipt_id uuid NOT NULL,event_id uuid NOT NULL,consumer_workload_id text NOT NULL,
 authorization_version text NOT NULL CHECK(length(authorization_version) BETWEEN 1 AND 128),
 outcome text NOT NULL CHECK(outcome IN ('processed','duplicate')),duplicate_of_receipt_id uuid,
 audit_event_id uuid NOT NULL,recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),correlation_id uuid NOT NULL,
 PRIMARY KEY(tenant_id,receipt_id),UNIQUE(tenant_id,receipt_id,event_id,outcome),
 FOREIGN KEY(tenant_id,event_id) REFERENCES qascp.event_outbox(tenant_id,event_id),
 FOREIGN KEY(tenant_id,audit_event_id) REFERENCES qascp.graph_audit(tenant_id,audit_event_id) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(tenant_id,duplicate_of_receipt_id) REFERENCES qascp.projection_receipt(tenant_id,receipt_id),
 CHECK((outcome='duplicate')=(duplicate_of_receipt_id IS NOT NULL))
);
CREATE UNIQUE INDEX one_processed_event ON qascp.projection_receipt(tenant_id,event_id) WHERE outcome='processed';
ALTER TABLE qascp.event_record ADD CONSTRAINT event_projection_provenance
 UNIQUE(tenant_id,resource_id,observation_id,resolution_id,connector_id,canonical_source_id,observation_digest,outbox_event_id);
CREATE TABLE qascp.event_projection (
 tenant_id uuid NOT NULL,resource_id uuid NOT NULL,notification_id uuid NOT NULL,resolution_id uuid NOT NULL,
 connector_id uuid NOT NULL,canonical_source_id uuid NOT NULL,observation_id uuid NOT NULL,observation_digest text NOT NULL,
 generation_id uuid NOT NULL,commit_position bigint NOT NULL CHECK(commit_position>0),
 receipt_id uuid NOT NULL,receipt_outcome text NOT NULL DEFAULT 'processed' CHECK(receipt_outcome='processed'),
 confidence double precision NOT NULL CHECK(confidence>=0 AND confidence<=1),
 valid_from timestamptz NOT NULL,recorded_at timestamptz NOT NULL,edge_count integer NOT NULL CHECK(edge_count BETWEEN 1 AND 100),
 PRIMARY KEY(tenant_id,resource_id),UNIQUE(tenant_id,generation_id,commit_position),
 UNIQUE(tenant_id,resource_id,resolution_id),
 FOREIGN KEY(tenant_id,resource_id,observation_id,resolution_id,connector_id,canonical_source_id,observation_digest,notification_id)
  REFERENCES qascp.event_record(tenant_id,resource_id,observation_id,resolution_id,connector_id,canonical_source_id,observation_digest,outbox_event_id),
 FOREIGN KEY(tenant_id,notification_id,resource_id,observation_digest) REFERENCES qascp.event_outbox(tenant_id,event_id,resource_id,payload_digest),
 FOREIGN KEY(tenant_id,observation_id,resolution_id,connector_id,observation_digest)
  REFERENCES qascp.observation_resolution(tenant_id,observation_id,resolution_id,connector_id,observation_digest),
 FOREIGN KEY(tenant_id,connector_id,canonical_source_id) REFERENCES qascp.connector_resolution_scope(tenant_id,connector_id,canonical_source_id),
 FOREIGN KEY(tenant_id,receipt_id,notification_id,receipt_outcome)
  REFERENCES qascp.projection_receipt(tenant_id,receipt_id,event_id,outcome) DEFERRABLE INITIALLY DEFERRED,
 CHECK(valid_from<=recorded_at)
);
CREATE TABLE qascp.event_projection_edge (
 tenant_id uuid NOT NULL,edge_id uuid NOT NULL,event_resource_id uuid NOT NULL,resolution_id uuid NOT NULL,
 target_id uuid NOT NULL,target_kind text NOT NULL DEFAULT 'asset' CHECK(target_kind='asset'),
 PRIMARY KEY(tenant_id,edge_id),UNIQUE(tenant_id,event_resource_id,target_id),
 FOREIGN KEY(tenant_id,event_resource_id,resolution_id) REFERENCES qascp.event_projection(tenant_id,resource_id,resolution_id),
 FOREIGN KEY(tenant_id,target_id,target_kind) REFERENCES qascp.resource_registry(tenant_id,resource_id,resource_kind)
);
DO $rls$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['projector_grant','projection_receipt','event_projection','event_projection_edge'] LOOP
  EXECUTE format('ALTER TABLE qascp.%I OWNER TO qascp_owner',tab);
  EXECUTE format('ALTER TABLE qascp.%I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('ALTER TABLE qascp.%I FORCE ROW LEVEL SECURITY',tab);
  EXECUTE format('REVOKE ALL ON qascp.%I FROM PUBLIC',tab);
  EXECUTE format('CREATE POLICY tenant_boundary ON qascp.%I USING (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid)',tab);
 END LOOP;
END $rls$;

CREATE FUNCTION qascp.lock_projector_scope(t uuid,c uuid)
RETURNS TABLE(source_id uuid,policy_version text) LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $scope$
DECLARE scope record; cm record; reg record; src record; grant_row record;
BEGIN
 SELECT r.actor_id,s.canonical_source_id INTO scope FROM qascp.connector_registration r
 JOIN qascp.connector_resolution_scope s USING(tenant_id,connector_id) WHERE r.tenant_id=t AND r.connector_id=c;
 IF NOT FOUND THEN RETURN; END IF;
 SELECT m.active,m.actor_type,m.permissions,m.authorization_version INTO cm FROM qascp.membership m
 WHERE m.tenant_id=t AND m.actor_id=scope.actor_id FOR SHARE OF m;
 IF NOT FOUND OR NOT cm.active OR cm.actor_type<>'connector' OR ('observations:write'=ANY(cm.permissions)) IS NOT TRUE THEN RETURN; END IF;
 SELECT r.active,r.authorization_version INTO reg FROM qascp.connector_registration r WHERE r.tenant_id=t AND r.connector_id=c FOR SHARE OF r;
 IF NOT FOUND OR NOT reg.active THEN RETURN; END IF;
 SELECT s.active,s.version INTO src FROM qascp.inventory_source s WHERE s.tenant_id=t AND s.source_id=scope.canonical_source_id FOR SHARE OF s;
 IF NOT FOUND OR NOT src.active THEN RETURN; END IF;
 PERFORM 1 FROM qascp.connector_resolution_scope s WHERE s.tenant_id=t AND s.connector_id=c AND s.canonical_source_id=scope.canonical_source_id FOR SHARE OF s;
 IF NOT FOUND THEN RETURN; END IF;
 SELECT g.active,g.version INTO grant_row FROM qascp.projector_grant g WHERE g.tenant_id=t AND g.connector_id=c
 AND g.canonical_source_id=scope.canonical_source_id AND g.principal_login=session_user FOR SHARE OF g;
 IF NOT FOUND OR NOT grant_row.active THEN RETURN; END IF;
 RETURN QUERY SELECT scope.canonical_source_id,cm.authorization_version::text||'.'||reg.authorization_version::text||'.'||src.version::text||'.'||grant_row.version::text;
END $scope$;
ALTER FUNCTION qascp.lock_projector_scope(uuid,uuid) OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.lock_projector_scope(uuid,uuid) FROM PUBLIC;

CREATE FUNCTION qascp.lock_projection_event(t uuid,e uuid)
RETURNS TABLE(connector_id uuid,source_id uuid,policy_version text) LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $event$
DECLARE c uuid; authority record;
BEGIN
 SELECT r.connector_id INTO c FROM qascp.event_record r WHERE r.tenant_id=t AND r.resource_id=e;
 IF NOT FOUND THEN RETURN; END IF;
 SELECT * INTO authority FROM qascp.lock_projector_scope(t,c);
 IF NOT FOUND THEN RETURN; END IF;
 RETURN QUERY SELECT c,authority.source_id,authority.policy_version;
END $event$;
ALTER FUNCTION qascp.lock_projection_event(uuid,uuid) OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.lock_projection_event(uuid,uuid) FROM PUBLIC;

CREATE FUNCTION qascp.lock_event_graph_scopes(t uuid,h uuid)
RETURNS TABLE(connector_id uuid,source_id uuid,policy_version text) LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $visible$
DECLARE member record; candidate record; authority record; acl record; inv record; inspected integer:=0;
BEGIN
 SELECT m.active,m.actor_type,m.permissions INTO member FROM qascp.membership m WHERE m.tenant_id=t AND m.actor_id=h FOR SHARE OF m;
 IF NOT FOUND OR NOT member.active OR member.actor_type<>'user' OR ('inventory:write'=ANY(member.permissions)) IS NOT TRUE THEN RETURN; END IF;
 FOR candidate IN SELECT a.connector_id FROM qascp.connector_resolution_acl a WHERE a.tenant_id=t AND a.actor_id=h AND a.active ORDER BY a.connector_id LIMIT 10002 LOOP
  inspected=inspected+1;
  IF inspected>10001 THEN RAISE EXCEPTION 'Event policy input bound exceeded' USING ERRCODE='54000'; END IF;
  SELECT * INTO authority FROM qascp.lock_projector_scope(t,candidate.connector_id);
  IF NOT FOUND THEN CONTINUE; END IF;
  SELECT a.active,a.version,a.permissions INTO inv FROM qascp.inventory_acl a WHERE a.tenant_id=t AND a.source_id=authority.source_id AND a.actor_id=h FOR SHARE OF a;
  IF NOT FOUND OR NOT inv.active OR ('read'=ANY(inv.permissions)) IS NOT TRUE OR ('write'=ANY(inv.permissions)) IS NOT TRUE THEN CONTINUE; END IF;
  SELECT a.active,a.version INTO acl FROM qascp.connector_resolution_acl a WHERE a.tenant_id=t AND a.connector_id=candidate.connector_id AND a.actor_id=h FOR SHARE OF a;
  IF NOT FOUND OR NOT acl.active THEN CONTINUE; END IF;
  RETURN QUERY SELECT candidate.connector_id,authority.source_id,authority.policy_version||'.'||inv.version::text||'.'||acl.version::text;
 END LOOP;
END $visible$;
ALTER FUNCTION qascp.lock_event_graph_scopes(uuid,uuid) OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.lock_event_graph_scopes(uuid,uuid) FROM PUBLIC;

CREATE FUNCTION qascp.complete_projection() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $complete$
DECLARE t uuid; e uuid; p record; expected uuid[]; actual uuid[]; s record; origin record;
BEGIN
 t=NEW.tenant_id;
 IF TG_TABLE_NAME='projection_receipt' THEN
  IF NEW.outcome='duplicate' THEN
   SELECT * INTO origin FROM qascp.projection_receipt r WHERE r.tenant_id=t AND r.receipt_id=NEW.duplicate_of_receipt_id;
   IF NOT FOUND OR origin.outcome<>'processed' OR origin.event_id<>NEW.event_id THEN RAISE EXCEPTION 'Invalid duplicate receipt' USING ERRCODE='23514'; END IF;
   RETURN NULL;
  END IF;
  SELECT x.resource_id INTO e FROM qascp.event_projection x WHERE x.tenant_id=t AND x.receipt_id=NEW.receipt_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'Receipt without projection' USING ERRCODE='23514'; END IF;
 ELSIF TG_TABLE_NAME='event_projection_edge' THEN e=NEW.event_resource_id;
 ELSE e=NEW.resource_id; END IF;
 SELECT * INTO p FROM qascp.event_projection x WHERE x.tenant_id=t AND x.resource_id=e;
 SELECT array_agg(DISTINCT l.resource_id ORDER BY l.resource_id) INTO expected FROM qascp.observation_resolution_link l
 WHERE l.tenant_id=t AND l.resolution_id=p.resolution_id AND l.kind='asset';
 SELECT array_agg(x.target_id ORDER BY x.target_id) INTO actual FROM qascp.event_projection_edge x WHERE x.tenant_id=t AND x.event_resource_id=e;
 SELECT * INTO s FROM qascp.graph_state x WHERE x.tenant_id=t;
 IF p IS NULL OR expected IS NULL OR actual IS DISTINCT FROM expected OR cardinality(actual)<>p.edge_count
  OR s IS NULL OR s.generation_id<>p.generation_id OR s.commit_position<p.commit_position THEN
  RAISE EXCEPTION 'Incomplete projection effects or checkpoint' USING ERRCODE='23514';
 END IF;
 RETURN NULL;
END $complete$;
ALTER FUNCTION qascp.complete_projection() OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.complete_projection() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER complete_projection_header AFTER INSERT ON qascp.event_projection DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION qascp.complete_projection();
CREATE CONSTRAINT TRIGGER complete_projection_edges AFTER INSERT ON qascp.event_projection_edge DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION qascp.complete_projection();
CREATE CONSTRAINT TRIGGER complete_projection_receipt AFTER INSERT ON qascp.projection_receipt DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION qascp.complete_projection();
CREATE VIEW qascp.projection_receipt_document WITH(security_invoker=true) AS SELECT tenant_id,receipt_id,
 jsonb_build_object('schema_version','2.0','receipt_id',receipt_id,'tenant_id',tenant_id,'event_id',event_id,
 'logical_consumer_id','qascp.controlled-observed-on','consumer_version','0.1','purpose','event-observed-on',
 'input_version','event-materialization:0.1','consumer_workload_id',consumer_workload_id,'authorization_version',authorization_version,
 'outcome',outcome,'audit_event_id',audit_event_id,'recorded_at',to_char(recorded_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
 'correlation_id',correlation_id)||CASE WHEN duplicate_of_receipt_id IS NOT NULL THEN jsonb_build_object('duplicate_of_receipt_id',duplicate_of_receipt_id) ELSE '{}'::jsonb END AS document
 FROM qascp.projection_receipt;
ALTER VIEW qascp.projection_receipt_document OWNER TO qascp_owner;
REVOKE ALL ON qascp.projection_receipt_document FROM PUBLIC;
DO $triggers$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['connector_registration','connector_resolution_acl','projector_grant'] LOOP
  EXECUTE format('CREATE TRIGGER invalidate_event_graph AFTER UPDATE OR DELETE ON qascp.%I FOR EACH ROW EXECUTE FUNCTION qascp.graph_snapshot_invalidate()',tab);
 END LOOP;
END $triggers$;
DO $grants$ DECLARE item record; BEGIN
 FOR item IN SELECT login_name,tenant_id FROM qascp_meta.role_tenant LOOP
  IF item.login_name::text<>'qascp_t_'||replace(item.tenant_id::text,'-','') THEN RAISE EXCEPTION 'Invalid tenant role'; END IF;
  EXECUTE format('GRANT SELECT,INSERT ON qascp.projection_receipt,qascp.event_projection,qascp.event_projection_edge TO %I',item.login_name);
  EXECUTE format('GRANT SELECT ON qascp.projection_receipt_document TO %I',item.login_name);
  EXECUTE format('GRANT EXECUTE ON FUNCTION qascp.lock_projection_event(uuid,uuid),qascp.lock_event_graph_scopes(uuid,uuid) TO %I',item.login_name);
 END LOOP;
END $grants$;
