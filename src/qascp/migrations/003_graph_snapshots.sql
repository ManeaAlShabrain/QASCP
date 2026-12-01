CREATE TABLE qascp.graph_snapshot (
 tenant_id uuid NOT NULL REFERENCES qascp.tenant_profile,
 snapshot_id uuid NOT NULL, principal_id uuid NOT NULL,
 authorization_version text NOT NULL CHECK(length(authorization_version) BETWEEN 1 AND 128),
 knowledge_cutoff timestamptz NOT NULL, expires_at timestamptz NOT NULL,
 payload jsonb NOT NULL,
 PRIMARY KEY(tenant_id,snapshot_id),
 FOREIGN KEY(tenant_id,principal_id) REFERENCES qascp.membership(tenant_id,actor_id),
 CHECK(expires_at>knowledge_cutoff AND expires_at<=knowledge_cutoff+interval '300 seconds'),
 CHECK((jsonb_typeof(payload)='object' AND payload->>'storage_version'='0.1'
   AND payload->>'snapshot_id'=snapshot_id::text
   AND payload#>>'{scope,tenant_id}'=tenant_id::text
   AND payload#>>'{scope,principal_id}'=principal_id::text
   AND payload#>>'{scope,authorization_version}'=authorization_version
   AND (payload->>'knowledge_cutoff')::timestamptz=knowledge_cutoff
   AND (payload->>'valid_at')::timestamptz=knowledge_cutoff
   AND (payload->>'expires_at')::timestamptz=expires_at
   AND jsonb_typeof(payload->'nodes')='array' AND jsonb_array_length(payload->'nodes')<=10001
   AND jsonb_typeof(payload->'edges')='array' AND jsonb_array_length(payload->'edges')<=50000
   AND octet_length(payload::text)<=16777216) IS TRUE)
);
CREATE INDEX graph_snapshot_expiry ON qascp.graph_snapshot(tenant_id,expires_at);
CREATE TABLE qascp.graph_snapshot_audit (
 tenant_id uuid NOT NULL REFERENCES qascp.tenant_profile, audit_event_id uuid NOT NULL,
 schema_version text NOT NULL CHECK(schema_version='1.0'),
 actor_id text NOT NULL CHECK(length(actor_id) BETWEEN 1 AND 256),
 actor_type text NOT NULL CHECK(actor_type='workload'),
 authorization_version text NOT NULL CHECK(authorization_version='snapshot-storage-policy-0.1'),
 action text NOT NULL CHECK(action IN ('graph.snapshot.create','graph.snapshot.delete','graph.snapshot.read')),
 resource_type text NOT NULL CHECK(resource_type='graph_snapshot'), resource_id text NOT NULL,
 outcome text NOT NULL CHECK(outcome IN ('succeeded','denied')),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(), correlation_id uuid NOT NULL,
 PRIMARY KEY(tenant_id,audit_event_id)
);
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['graph_snapshot','graph_snapshot_audit'] LOOP
  EXECUTE format('ALTER TABLE qascp.%I OWNER TO qascp_owner',tab);
  EXECUTE format('ALTER TABLE qascp.%I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('ALTER TABLE qascp.%I FORCE ROW LEVEL SECURITY',tab);
  EXECUTE format('REVOKE ALL ON qascp.%I FROM PUBLIC',tab);
  EXECUTE format('CREATE POLICY tenant_boundary ON qascp.%I USING (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid) WITH CHECK (tenant_id=qascp_meta.bound_tenant() AND tenant_id=NULLIF(current_setting(''qascp.tenant_id'',true),'''')::uuid)',tab);
 END LOOP;
END $$;

CREATE FUNCTION qascp.lock_graph_member(p_tenant uuid,p_actor uuid)
RETURNS TABLE(active boolean,actor_type text,permissions text[])
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp
AS 'SELECT m.active,m.actor_type,m.permissions FROM qascp.membership m WHERE m.tenant_id=p_tenant AND m.actor_id=p_actor FOR SHARE';
ALTER FUNCTION qascp.lock_graph_member(uuid,uuid) OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.lock_graph_member(uuid,uuid) FROM PUBLIC;

-- A table owner takes the read lock without giving runtime UPDATE privileges.
-- FORCE RLS still applies the actual session_user's tenant binding.
CREATE FUNCTION qascp.lock_graph_snapshot(p_tenant uuid,p_snapshot uuid,p_principal uuid,p_version text)
RETURNS TABLE(payload_text text) LANGUAGE sql VOLATILE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS 'SELECT s.payload::text FROM qascp.graph_snapshot s
 WHERE s.tenant_id=p_tenant AND s.snapshot_id=p_snapshot AND s.principal_id=p_principal
 AND s.authorization_version=p_version AND s.knowledge_cutoff<=clock_timestamp()
 AND s.expires_at>clock_timestamp() FOR SHARE';
ALTER FUNCTION qascp.lock_graph_snapshot(uuid,uuid,uuid,text) OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.lock_graph_snapshot(uuid,uuid,uuid,text) FROM PUBLIC;

CREATE FUNCTION qascp.graph_snapshot_admit() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,pg_temp AS $$ DECLARE member record; BEGIN
 IF TG_OP='UPDATE' THEN RAISE EXCEPTION 'Immutable snapshot' USING ERRCODE='23514'; END IF;
 IF current_setting('transaction_isolation')<>'read committed' THEN
  RAISE EXCEPTION 'Unsupported snapshot isolation profile' USING ERRCODE='23514';
 END IF;
 -- Policy/resource locks must precede this tenant-wide quota lock.
 SELECT * INTO member FROM qascp.lock_graph_member(NEW.tenant_id,NEW.principal_id);
 IF NOT FOUND OR NOT member.active OR member.actor_type<>'user' OR ('graph:read'=ANY(member.permissions)) IS NOT TRUE THEN
  RAISE EXCEPTION 'Snapshot unavailable' USING ERRCODE='42501';
 END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('qascp.snapshot:'||NEW.tenant_id::text,0));
 DELETE FROM qascp.graph_snapshot WHERE tenant_id=NEW.tenant_id AND expires_at<=clock_timestamp();
 IF NEW.knowledge_cutoff>clock_timestamp() OR NEW.expires_at<=clock_timestamp() THEN
  RAISE EXCEPTION 'Snapshot expired' USING ERRCODE='23514';
 END IF;
 IF (SELECT count(*) FROM qascp.graph_snapshot WHERE tenant_id=NEW.tenant_id)>=20 THEN
  RAISE EXCEPTION 'Snapshot capacity unavailable' USING ERRCODE='54000';
 END IF;
 RETURN NEW;
END $$;
ALTER FUNCTION qascp.graph_snapshot_admit() OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.graph_snapshot_admit() FROM PUBLIC;
CREATE TRIGGER graph_snapshot_admit BEFORE INSERT OR UPDATE ON qascp.graph_snapshot
FOR EACH ROW EXECUTE FUNCTION qascp.graph_snapshot_admit();

CREATE FUNCTION qascp.graph_snapshot_mutation_audit() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,pg_temp AS $$ DECLARE t uuid; s uuid; BEGIN
 IF TG_OP='DELETE' THEN t=OLD.tenant_id; s=OLD.snapshot_id; ELSE t=NEW.tenant_id; s=NEW.snapshot_id; END IF;
 INSERT INTO qascp.graph_snapshot_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,
  authorization_version,action,resource_type,resource_id,outcome,correlation_id)
 VALUES(t,gen_random_uuid(),'1.0','db:'||session_user,'workload','snapshot-storage-policy-0.1',
  CASE WHEN TG_OP='DELETE' THEN 'graph.snapshot.delete' ELSE 'graph.snapshot.create' END,
  'graph_snapshot',s::text,'succeeded',
  COALESCE(NULLIF(current_setting('qascp.snapshot_correlation',true),'')::uuid,gen_random_uuid()));
 RETURN NULL;
END $$;
ALTER FUNCTION qascp.graph_snapshot_mutation_audit() OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.graph_snapshot_mutation_audit() FROM PUBLIC;
CREATE TRIGGER graph_snapshot_mutation_audit AFTER INSERT OR DELETE ON qascp.graph_snapshot
FOR EACH ROW EXECUTE FUNCTION qascp.graph_snapshot_mutation_audit();

CREATE FUNCTION qascp.graph_snapshot_invalidate() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog,pg_temp AS $$ DECLARE t uuid; a uuid; BEGIN
 IF TG_OP='DELETE' THEN t=OLD.tenant_id; ELSE t=NEW.tenant_id; END IF;
 -- An INSERT cannot restore previously deleted snapshots or cursor identities.
 IF TG_TABLE_NAME='membership' THEN
  IF TG_OP='DELETE' THEN a=OLD.actor_id; ELSE a=NEW.actor_id; END IF;
 ELSIF TG_TABLE_NAME='inventory_acl' THEN
  IF TG_OP='DELETE' THEN a=OLD.actor_id; ELSE a=NEW.actor_id; END IF;
 END IF;
 DELETE FROM qascp.graph_snapshot WHERE tenant_id=t AND (a IS NULL OR principal_id=a);
 RETURN NULL;
END $$;
ALTER FUNCTION qascp.graph_snapshot_invalidate() OWNER TO qascp_owner;
REVOKE ALL ON FUNCTION qascp.graph_snapshot_invalidate() FROM PUBLIC;
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['membership','inventory_acl','inventory_source','source_binding','resource_registry','asset_record','identity_record'] LOOP
  EXECUTE format('CREATE TRIGGER invalidate_graph_snapshot AFTER INSERT OR UPDATE OR DELETE ON qascp.%I FOR EACH ROW EXECUTE FUNCTION qascp.graph_snapshot_invalidate()',tab);
 END LOOP;
END $$;

DO $$ DECLARE item record; BEGIN
 FOR item IN SELECT login_name,tenant_id FROM qascp_meta.role_tenant LOOP
  IF item.login_name::text<>'qascp_t_'||replace(item.tenant_id::text,'-','') THEN RAISE EXCEPTION 'Invalid tenant role binding'; END IF;
  EXECUTE format('GRANT SELECT,INSERT,DELETE ON qascp.graph_snapshot TO %I',item.login_name);
  EXECUTE format('GRANT INSERT ON qascp.graph_snapshot_audit TO %I',item.login_name);
  EXECUTE format('GRANT EXECUTE ON FUNCTION qascp.lock_graph_member(uuid,uuid) TO %I',item.login_name);
  EXECUTE format('GRANT EXECUTE ON FUNCTION qascp.lock_graph_snapshot(uuid,uuid,uuid,text) TO %I',item.login_name);
 END LOOP;
END $$;
