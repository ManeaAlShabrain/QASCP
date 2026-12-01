ALTER TABLE qascp.source_binding ADD CONSTRAINT source_binding_resolution_ref
 UNIQUE(tenant_id,source_id,resource_id,resource_kind);
ALTER TABLE qascp.external_observation ADD CONSTRAINT external_observation_resolution_ref
 UNIQUE(tenant_id,observation_id,connector_id,payload_digest);
CREATE TABLE qascp.connector_resolution_scope (
 tenant_id uuid NOT NULL,connector_id uuid NOT NULL,canonical_source_id uuid NOT NULL,
 PRIMARY KEY(tenant_id,connector_id),UNIQUE(tenant_id,connector_id,canonical_source_id),
 FOREIGN KEY(tenant_id,connector_id) REFERENCES qascp.connector_registration,
 FOREIGN KEY(tenant_id,canonical_source_id) REFERENCES qascp.inventory_source
);
CREATE TABLE qascp.connector_resolution_acl (
 tenant_id uuid NOT NULL,connector_id uuid NOT NULL,actor_id uuid NOT NULL,
 active boolean NOT NULL,version bigint NOT NULL CHECK(version>0),
 PRIMARY KEY(tenant_id,connector_id,actor_id),
 FOREIGN KEY(tenant_id,connector_id) REFERENCES qascp.connector_resolution_scope,
 FOREIGN KEY(tenant_id,actor_id) REFERENCES qascp.membership(tenant_id,actor_id)
);
CREATE TABLE qascp.resolution_audit (
 tenant_id uuid NOT NULL REFERENCES qascp.tenant_profile,audit_event_id uuid NOT NULL,
 schema_version text NOT NULL CHECK(schema_version='1.0'),actor_id text NOT NULL CHECK(length(actor_id) BETWEEN 1 AND 256),
 actor_type text NOT NULL CHECK(actor_type IN ('user','workload','connector','system')),
 authorization_version text NOT NULL CHECK(length(authorization_version) BETWEEN 1 AND 128),
 action text NOT NULL CHECK(action IN ('resolution.authorize','resolution.write','resolution.read')),
 resource_type text NOT NULL CHECK(resource_type IN ('connector','observation')),
 resource_id uuid NOT NULL,outcome text NOT NULL CHECK(outcome IN ('succeeded','denied')),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),correlation_id uuid NOT NULL,
 payload_digest text CHECK(payload_digest ~ '^[a-f0-9]{64}$'),PRIMARY KEY(tenant_id,audit_event_id)
);
CREATE TABLE qascp.canonical_source_map (
 tenant_id uuid NOT NULL,connector_id uuid NOT NULL,kind text NOT NULL CHECK(kind IN ('asset','identity')),
 source_key bytea NOT NULL CHECK(octet_length(source_key) BETWEEN 1 AND 1024),
 canonical_source_id uuid NOT NULL,resource_id uuid NOT NULL,
 PRIMARY KEY(tenant_id,connector_id,kind,source_key),
 UNIQUE(tenant_id,connector_id,kind,source_key,resource_id),
 FOREIGN KEY(tenant_id,connector_id,canonical_source_id) REFERENCES qascp.connector_resolution_scope(tenant_id,connector_id,canonical_source_id),
 FOREIGN KEY(tenant_id,canonical_source_id,resource_id,kind) REFERENCES qascp.source_binding(tenant_id,source_id,resource_id,resource_kind)
);
CREATE TABLE qascp.observation_resolution (
 tenant_id uuid NOT NULL,resolution_id uuid NOT NULL,observation_id uuid NOT NULL,connector_id uuid NOT NULL,
 observation_digest text NOT NULL,command_digest text NOT NULL CHECK(command_digest ~ '^[a-f0-9]{64}$'),
 binding_count integer NOT NULL CHECK(binding_count BETWEEN 1 AND 100),actor_id uuid NOT NULL,
 audit_event_id uuid NOT NULL,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,resolution_id),UNIQUE(tenant_id,observation_id),UNIQUE(tenant_id,resolution_id,connector_id),
 FOREIGN KEY(tenant_id,observation_id,connector_id,observation_digest)
  REFERENCES qascp.external_observation(tenant_id,observation_id,connector_id,payload_digest),
 FOREIGN KEY(tenant_id,actor_id) REFERENCES qascp.membership(tenant_id,actor_id),
 FOREIGN KEY(tenant_id,audit_event_id) REFERENCES qascp.resolution_audit(tenant_id,audit_event_id) DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE qascp.observation_resolution_link (
 tenant_id uuid NOT NULL,resolution_id uuid NOT NULL,connector_id uuid NOT NULL,kind text NOT NULL,
 source_key bytea NOT NULL,resource_id uuid NOT NULL,
 PRIMARY KEY(tenant_id,resolution_id,kind,source_key),
 FOREIGN KEY(tenant_id,resolution_id,connector_id) REFERENCES qascp.observation_resolution(tenant_id,resolution_id,connector_id),
 FOREIGN KEY(tenant_id,connector_id,kind,source_key,resource_id) REFERENCES qascp.canonical_source_map(tenant_id,connector_id,kind,source_key,resource_id)
);
DO $rls$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['connector_resolution_scope','connector_resolution_acl','resolution_audit','canonical_source_map','observation_resolution','observation_resolution_link'] LOOP
  EXECUTE format('ALTER TABLE qascp.%I OWNER TO qascp_owner',tab);
  EXECUTE format('ALTER TABLE qascp.%I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('ALTER TABLE qascp.%I FORCE ROW LEVEL SECURITY',tab);
  EXECUTE format('REVOKE ALL ON qascp.%I FROM PUBLIC',tab);
  EXECUTE format('CREATE POLICY tenant_boundary ON qascp.%I USING (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid)',tab);
 END LOOP;
END $rls$;
CREATE FUNCTION qascp.lock_resolution_observation(t uuid,o uuid,h uuid)
RETURNS TABLE(connector_id uuid,canonical_source_id uuid,normalized_text text,payload_digest text,policy_version text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $authority$
DECLARE candidate record; cm record; reg record; src record; inv record; acl record; sc record;
BEGIN
 SELECT e.connector_id,r.actor_id,s.canonical_source_id INTO candidate
 FROM qascp.external_observation e JOIN qascp.connector_registration r USING(tenant_id,connector_id)
 JOIN qascp.connector_resolution_scope s USING(tenant_id,connector_id)
 JOIN qascp.connector_resolution_acl a USING(tenant_id,connector_id)
 WHERE e.tenant_id=t AND e.observation_id=o AND a.actor_id=h AND a.active;
 IF NOT FOUND THEN RETURN; END IF;
 SELECT m.active,m.actor_type,m.authorization_version,m.permissions INTO cm FROM qascp.membership m
 WHERE m.tenant_id=t AND m.actor_id=candidate.actor_id FOR SHARE OF m;
 IF NOT FOUND OR NOT cm.active OR cm.actor_type<>'connector' OR ('observations:write'=ANY(cm.permissions)) IS NOT TRUE THEN RETURN; END IF;
 SELECT r.active,r.authorization_version INTO reg FROM qascp.connector_registration r
 WHERE r.tenant_id=t AND r.connector_id=candidate.connector_id AND r.actor_id=candidate.actor_id FOR SHARE OF r;
 IF NOT FOUND OR NOT reg.active THEN RETURN; END IF;
 SELECT s.active,s.version INTO src FROM qascp.inventory_source s
 WHERE s.tenant_id=t AND s.source_id=candidate.canonical_source_id FOR SHARE OF s;
 IF NOT FOUND OR NOT src.active THEN RETURN; END IF;
 SELECT a.active,a.permissions,a.version INTO inv FROM qascp.inventory_acl a
 WHERE a.tenant_id=t AND a.source_id=candidate.canonical_source_id AND a.actor_id=h FOR SHARE OF a;
 IF NOT FOUND OR NOT inv.active OR ('read'=ANY(inv.permissions)) IS NOT TRUE OR ('write'=ANY(inv.permissions)) IS NOT TRUE THEN RETURN; END IF;
 SELECT s.canonical_source_id INTO sc FROM qascp.connector_resolution_scope s
 WHERE s.tenant_id=t AND s.connector_id=candidate.connector_id FOR SHARE OF s;
 IF NOT FOUND OR sc.canonical_source_id<>candidate.canonical_source_id THEN RETURN; END IF;
 SELECT a.active,a.version INTO acl FROM qascp.connector_resolution_acl a
 WHERE a.tenant_id=t AND a.connector_id=candidate.connector_id AND a.actor_id=h FOR SHARE OF a;
 IF NOT FOUND OR NOT acl.active THEN RETURN; END IF;
 RETURN QUERY SELECT e.connector_id,candidate.canonical_source_id,e.normalized_text,e.payload_digest,
  cm.authorization_version::text||'.'||reg.authorization_version::text||'.'||src.version::text||'.'||inv.version::text||'.'||acl.version::text
 FROM qascp.external_observation e WHERE e.tenant_id=t AND e.observation_id=o AND e.connector_id=candidate.connector_id;
END $authority$;
ALTER FUNCTION qascp.lock_resolution_observation(uuid,uuid,uuid) OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.lock_resolution_observation(uuid,uuid,uuid) FROM PUBLIC;
DO $grants$ DECLARE item record; BEGIN
 FOR item IN SELECT login_name,tenant_id FROM qascp_meta.role_tenant LOOP
  IF item.login_name::text<>'qascp_t_'||replace(item.tenant_id::text,'-','') THEN RAISE EXCEPTION 'Invalid tenant role'; END IF;
  EXECUTE format('GRANT SELECT,INSERT ON qascp.canonical_source_map,qascp.observation_resolution,qascp.observation_resolution_link TO %I',item.login_name);
  EXECUTE format('GRANT INSERT ON qascp.resolution_audit TO %I',item.login_name);
  EXECUTE format('GRANT EXECUTE ON FUNCTION qascp.lock_resolution_observation(uuid,uuid,uuid) TO %I',item.login_name);
 END LOOP;
END $grants$;
