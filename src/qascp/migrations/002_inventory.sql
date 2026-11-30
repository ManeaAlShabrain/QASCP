CREATE TABLE qascp.inventory_source (
 tenant_id uuid NOT NULL REFERENCES qascp.tenant_profile,
 source_id uuid NOT NULL, source_kind text NOT NULL CHECK(source_kind='manual'),
 owner_actor_id uuid NOT NULL, display_name text NOT NULL CHECK(length(display_name) BETWEEN 1 AND 256),
 active boolean NOT NULL DEFAULT true, version bigint NOT NULL DEFAULT 1 CHECK(version BETWEEN 1 AND 2147483647),
 PRIMARY KEY(tenant_id,source_id), FOREIGN KEY(tenant_id,owner_actor_id) REFERENCES qascp.membership(tenant_id,actor_id)
);
CREATE TABLE qascp.inventory_acl (
 tenant_id uuid NOT NULL, source_id uuid NOT NULL, actor_id uuid NOT NULL,
 permissions text[] NOT NULL CHECK(permissions <@ ARRAY['read','write','manage']::text[]),
 active boolean NOT NULL, version bigint NOT NULL CHECK(version BETWEEN 1 AND 2147483647),
 PRIMARY KEY(tenant_id,source_id,actor_id),
 FOREIGN KEY(tenant_id,source_id) REFERENCES qascp.inventory_source,
 FOREIGN KEY(tenant_id,actor_id) REFERENCES qascp.membership(tenant_id,actor_id)
);
CREATE TABLE qascp.resource_registry (
 tenant_id uuid NOT NULL REFERENCES qascp.tenant_profile, resource_id uuid NOT NULL,
 resource_kind text NOT NULL CHECK(resource_kind IN ('asset','identity')),
 version bigint NOT NULL DEFAULT 1 CHECK(version BETWEEN 1 AND 2147483647), PRIMARY KEY(tenant_id,resource_id),
 UNIQUE(tenant_id,resource_id,resource_kind)
);
CREATE TABLE qascp.asset_record (
 tenant_id uuid NOT NULL, resource_id uuid NOT NULL, resource_kind text NOT NULL DEFAULT 'asset' CHECK(resource_kind='asset'),
 asset_kind text NOT NULL CHECK(asset_kind IN ('application','database','service','endpoint','dataset')),
 display_name text NOT NULL CHECK(length(display_name) BETWEEN 1 AND 256),
 classification text NOT NULL CHECK(classification IN ('public','internal','confidential','restricted')),
 criticality text NOT NULL CHECK(criticality IN ('unknown','low','medium','high','critical')),
 PRIMARY KEY(tenant_id,resource_id),
 FOREIGN KEY(tenant_id,resource_id,resource_kind) REFERENCES qascp.resource_registry(tenant_id,resource_id,resource_kind) DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE qascp.identity_record (
 tenant_id uuid NOT NULL, resource_id uuid NOT NULL, resource_kind text NOT NULL DEFAULT 'identity' CHECK(resource_kind='identity'),
 identity_kind text NOT NULL CHECK(identity_kind IN ('human','service')),
 issuer text NOT NULL CHECK(length(issuer) BETWEEN 1 AND 256), subject text NOT NULL CHECK(length(subject) BETWEEN 1 AND 256),
 display_name text NOT NULL CHECK(length(display_name) BETWEEN 1 AND 256),
 status text NOT NULL CHECK(status IN ('active','disabled','unknown')), PRIMARY KEY(tenant_id,resource_id),
 FOREIGN KEY(tenant_id,resource_id,resource_kind) REFERENCES qascp.resource_registry(tenant_id,resource_id,resource_kind) DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE qascp.source_binding (
 tenant_id uuid NOT NULL, source_id uuid NOT NULL, source_record_id text NOT NULL CHECK(source_record_id ~ '^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,255}$'),
 resource_id uuid NOT NULL, resource_kind text NOT NULL CHECK(resource_kind IN ('asset','identity')),
 PRIMARY KEY(tenant_id,source_id,source_record_id), UNIQUE(tenant_id,resource_id),
 FOREIGN KEY(tenant_id,source_id) REFERENCES qascp.inventory_source,
 FOREIGN KEY(tenant_id,resource_id,resource_kind) REFERENCES qascp.resource_registry(tenant_id,resource_id,resource_kind) DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE qascp.inventory_audit (
 tenant_id uuid NOT NULL REFERENCES qascp.tenant_profile, audit_event_id uuid NOT NULL,
 schema_version text NOT NULL CHECK(schema_version='1.0'), actor_id text NOT NULL CHECK(length(actor_id) BETWEEN 1 AND 256),
 actor_type text NOT NULL CHECK(actor_type IN ('user','workload','connector','system')), authorization_version text NOT NULL,
 action text NOT NULL CHECK(action IN ('inventory.authorize','inventory.source.create','inventory.source.update','inventory.access.update','inventory.sources.read','inventory.resources.read','inventory.resource.read','inventory.resource.create','inventory.resource.update')),
 resource_type text NOT NULL CHECK(resource_type IN ('membership','inventory_source','source_access','resource','tenant')),
 resource_id text NOT NULL, outcome text NOT NULL CHECK(outcome IN ('succeeded','denied')),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(), correlation_id uuid NOT NULL,
 input_version text, payload_digest text CHECK(payload_digest ~ '^[a-f0-9]{64}$'), PRIMARY KEY(tenant_id,audit_event_id)
);

DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['inventory_source','inventory_acl','resource_registry','asset_record','identity_record','source_binding','inventory_audit'] LOOP
  EXECUTE format('ALTER TABLE qascp.%I OWNER TO qascp_owner',tab);
  EXECUTE format('ALTER TABLE qascp.%I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('ALTER TABLE qascp.%I FORCE ROW LEVEL SECURITY',tab);
  EXECUTE format('REVOKE ALL ON qascp.%I FROM PUBLIC',tab);
  EXECUTE format('CREATE POLICY tenant_boundary ON qascp.%I USING (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid)',tab);
 END LOOP;
END $$;

CREATE FUNCTION qascp.inventory_immutable() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,pg_temp AS $$ DECLARE field text; fields text[]; BEGIN
 fields=ARRAY['tenant_id']||CASE TG_TABLE_NAME
  WHEN 'inventory_source' THEN ARRAY['source_id','owner_actor_id','source_kind']
  WHEN 'inventory_acl' THEN ARRAY['source_id','actor_id']
  WHEN 'source_binding' THEN ARRAY['source_id','source_record_id','resource_id','resource_kind']
  WHEN 'resource_registry' THEN ARRAY['resource_id','resource_kind']
  WHEN 'asset_record' THEN ARRAY['resource_id','resource_kind','asset_kind']
  WHEN 'identity_record' THEN ARRAY['resource_id','resource_kind','identity_kind','issuer','subject'] END;
 FOREACH field IN ARRAY fields LOOP
  IF to_jsonb(NEW)->field IS DISTINCT FROM to_jsonb(OLD)->field THEN
   RAISE EXCEPTION 'Inventory identity is immutable' USING ERRCODE='23514';
  END IF;
 END LOOP;
 RETURN NEW;
END $$;
ALTER FUNCTION qascp.inventory_immutable() OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.inventory_immutable() FROM PUBLIC;
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['inventory_source','inventory_acl','resource_registry','asset_record','identity_record','source_binding'] LOOP
  EXECUTE format('CREATE TRIGGER immutable_inventory BEFORE UPDATE ON qascp.%I FOR EACH ROW EXECUTE FUNCTION qascp.inventory_immutable()',tab);
 END LOOP;
END $$;

CREATE FUNCTION qascp.inventory_integrity() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$ DECLARE t uuid; r uuid; k text; a integer; i integer; b integer; BEGIN
 IF TG_OP='DELETE' THEN t=OLD.tenant_id; r=OLD.resource_id; ELSE t=NEW.tenant_id; r=NEW.resource_id; END IF;
 SELECT resource_kind INTO k FROM qascp.resource_registry WHERE tenant_id=t AND resource_id=r;
 SELECT count(*) INTO a FROM qascp.asset_record WHERE tenant_id=t AND resource_id=r;
 SELECT count(*) INTO i FROM qascp.identity_record WHERE tenant_id=t AND resource_id=r;
 SELECT count(*) INTO b FROM qascp.source_binding WHERE tenant_id=t AND resource_id=r;
 IF (k='asset' AND (a<>1 OR i<>0 OR b<>1)) OR (k='identity' AND (i<>1 OR a<>0 OR b<>1)) OR (k IS NULL AND a+i+b<>0) THEN
  RAISE EXCEPTION 'Incomplete inventory ownership' USING ERRCODE='23514';
 END IF;
 RETURN NULL;
END $$;
ALTER FUNCTION qascp.inventory_integrity() OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.inventory_integrity() FROM PUBLIC;
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['resource_registry','asset_record','identity_record','source_binding'] LOOP
  EXECUTE format('CREATE CONSTRAINT TRIGGER complete_inventory AFTER INSERT OR UPDATE OR DELETE ON qascp.%I DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION qascp.inventory_integrity()',tab);
 END LOOP;
END $$;

CREATE FUNCTION qascp.lock_inventory_member(p_tenant uuid,p_actor uuid)
RETURNS TABLE(active boolean,actor_type text) LANGUAGE sql VOLATILE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS 'SELECT m.active,m.actor_type FROM qascp.membership m WHERE m.tenant_id=p_tenant AND m.actor_id=p_actor FOR SHARE';
ALTER FUNCTION qascp.lock_inventory_member(uuid,uuid) OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.lock_inventory_member(uuid,uuid) FROM PUBLIC;
CREATE INDEX binding_page ON qascp.source_binding(tenant_id,source_id,resource_id);

-- Existing runtime roles receive the same grants as newly provisioned roles.
DO $$ DECLARE item record; BEGIN
 FOR item IN SELECT login_name,tenant_id FROM qascp_meta.role_tenant LOOP
  IF item.login_name::text <> 'qascp_t_'||replace(item.tenant_id::text,'-','') THEN RAISE EXCEPTION 'Invalid tenant role binding'; END IF;
  EXECUTE format('GRANT SELECT,INSERT,UPDATE ON qascp.inventory_source,qascp.inventory_acl,qascp.resource_registry,qascp.asset_record,qascp.identity_record,qascp.source_binding TO %I',item.login_name);
  EXECUTE format('GRANT INSERT ON qascp.inventory_audit TO %I',item.login_name);
  EXECUTE format('GRANT EXECUTE ON FUNCTION qascp.lock_inventory_member(uuid,uuid) TO %I',item.login_name);
 END LOOP;
END $$;
