"""Original human-maintained inventory; source keys never imply entity merging."""

import hashlib
import json
import re
import unicodedata
import time
from uuid import uuid4

from .database import AccessDenied


class InventoryFault(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def fields(value, expected):
    if not isinstance(value, dict) or set(value) != set(expected):
        raise ValueError("Invalid inventory fields")


def text(value, *, source_key=False):
    if (not isinstance(value, str) or not 1 <= len(value) <= 256 or value.strip() != value
            or unicodedata.normalize("NFC", value) != value
            or any(unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in value)
            or (source_key and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,255}", value))):
        raise ValueError("Invalid inventory string")
    return value


def version(value, minimum=1):
    if type(value) is not int or not minimum <= value <= 2147483647:
        raise ValueError("Invalid expected version")
    return value


def resource(value):
    if not isinstance(value, dict):
        raise ValueError("Invalid resource")
    kind = value.get("resource_kind")
    if kind == "asset":
        fields(value, ("resource_kind", "asset_kind", "display_name", "classification", "criticality"))
        if (value["asset_kind"] not in ("application", "database", "service", "endpoint", "dataset")
                or value["classification"] not in ("public", "internal", "confidential", "restricted")
                or value["criticality"] not in ("unknown", "low", "medium", "high", "critical")):
            raise ValueError("Invalid asset classification")
    elif kind == "identity":
        fields(value, ("resource_kind", "identity_kind", "issuer", "subject", "display_name", "status"))
        if value["identity_kind"] not in ("human", "service") or value["status"] not in ("active", "disabled", "unknown"):
            raise ValueError("Invalid identity metadata")
        text(value["issuer"])
        text(value["subject"])
    else:
        raise ValueError("Unsupported inventory kind")
    text(value["display_name"])
    return value


class Inventory:
    def __init__(self, tenancy):
        self.tenancy = tenancy

    def run(self, tenant, identity, permission, action, resource_type, target, correlation, operation, payload=None):
        pool = self.tenancy.pools.get(tenant)
        if pool is None:
            raise AccessDenied()
        failure = None
        result = None
        with pool.connection(timeout=3) as conn:
            conn.operation_deadline = time.monotonic()+5
            with conn.transaction():
                conn.execute("SET LOCAL statement_timeout='2500ms'")
                conn.execute("SET LOCAL lock_timeout='1000ms'")
                conn.execute("SET LOCAL idle_in_transaction_session_timeout='3000ms'")
                conn.execute("SELECT set_config('qascp.tenant_id',%s,true)", (tenant,))
                member = conn.execute("SELECT actor_id::text,actor_type,active,authorization_version,permissions "
                                      "FROM qascp.lock_membership(%s,%s,%s)", (tenant, identity.issuer, identity.subject)).fetchone()
                if not member:
                    raise AccessDenied()
                actor, actor_type, active, authorization, permissions = member
                if actor_type != "user" or not active or permission not in permissions:
                    failure = AccessDenied()
                else:
                    try:
                        # Domain denials roll back callback work; known-member
                        # authorization denials never execute it. Both retain
                        # actual actor attribution and required denied audit.
                        with conn.transaction():
                            result = operation(conn, actor)
                    except InventoryFault as exc:
                        failure = exc
                audit_type, audit_target = resource_type, target
                if isinstance(result, dict) and "resource_id" in result:
                    audit_type, audit_target = "resource", result["resource_id"]
                digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest() if payload is not None else None
                conn.execute("INSERT INTO qascp.inventory_audit(tenant_id,audit_event_id,schema_version,actor_id,actor_type,"
                             "authorization_version,action,resource_type,resource_id,outcome,correlation_id,input_version,payload_digest) "
                             "VALUES (%s,%s,'1.0',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                             (tenant, str(uuid4()), actor, actor_type, str(authorization), action, audit_type, audit_target,
                              "denied" if failure else "succeeded", correlation,
                              str(payload["expected_version"]) if payload and "expected_version" in payload else None, digest))
        if failure:
            raise failure
        return result

    @staticmethod
    def source(conn, tenant, source_id, actor, capability="read", *, owner=False, mutation=False, exclusive=False):
        source = conn.execute("SELECT owner_actor_id::text,display_name,active,version FROM qascp.inventory_source "
                              "WHERE tenant_id=%s AND source_id=%s "+("FOR UPDATE" if exclusive else "FOR SHARE"), (tenant, source_id)).fetchone()
        acl = conn.execute("SELECT permissions,active FROM qascp.inventory_acl WHERE tenant_id=%s AND source_id=%s "
                           "AND actor_id=%s FOR SHARE", (tenant, source_id, actor)).fetchone()
        if not source or not acl or not acl[1] or capability not in acl[0] or (owner and source[0] != actor):
            raise InventoryFault(404, "not_found")
        if mutation and not source[2]:
            raise InventoryFault(409, "conflict")
        return source

    def create_source(self, conn, tenant, actor, source_id, name):
        conn.execute("INSERT INTO qascp.inventory_source VALUES (%s,%s,'manual',%s,%s,true,1)", (tenant, source_id, actor, name))
        conn.execute("INSERT INTO qascp.inventory_acl VALUES (%s,%s,%s,ARRAY['read','write','manage'],true,1)", (tenant, source_id, actor))
        return {"schema_version": "0.1", "source_id": source_id, "source_kind": "manual", "display_name": name,
                "owner_actor_id": actor, "active": True, "version": 1}

    def sources(self, conn, tenant, actor, limit, after):
        rows = conn.execute("SELECT s.source_id::text,s.display_name,s.owner_actor_id::text,s.active,s.version "
                            "FROM qascp.inventory_source s JOIN qascp.inventory_acl a USING(tenant_id,source_id) "
                            "WHERE s.tenant_id=%s AND a.actor_id=%s AND a.active AND 'read'=ANY(a.permissions) "
                            "AND s.source_id>%s::uuid ORDER BY s.source_id LIMIT %s FOR SHARE OF s,a", (tenant, actor, after, limit+1)).fetchall()
        return {"schema_version": "0.1", "items": [{"schema_version": "0.1", "source_id": r[0], "display_name": r[1], "owner_actor_id": r[2],
                 "source_kind": "manual", "active": r[3], "version": r[4]} for r in rows[:limit]], "next_after": rows[limit-1][0] if len(rows)>limit else None}

    def update_source(self, conn, tenant, actor, source_id, value):
        self.source(conn, tenant, source_id, actor, "manage", owner=True, exclusive=True)
        updated = conn.execute("UPDATE qascp.inventory_source SET display_name=%s,active=%s,version=version+1 "
                               "WHERE tenant_id=%s AND source_id=%s AND version=%s AND version<2147483647 RETURNING version",
                               (value["display_name"], value["active"], tenant, source_id, value["expected_version"])).fetchone()
        if not updated:
            raise InventoryFault(409, "conflict")
        return {"schema_version": "0.1", "source_id": source_id, "source_kind": "manual", "display_name": value["display_name"],
                "owner_actor_id": actor, "active": value["active"], "version": updated[0]}

    def access(self, conn, tenant, actor, source_id, target, value):
        self.source(conn, tenant, source_id, actor, "manage", owner=True, exclusive=True)
        if target == actor:
            raise InventoryFault(409, "conflict")
        member = conn.execute("SELECT active,actor_type FROM qascp.lock_inventory_member(%s,%s)", (tenant, target)).fetchone()
        if member != (True, "user"):
            raise InventoryFault(404, "not_found")
        row = conn.execute("SELECT version FROM qascp.inventory_acl WHERE tenant_id=%s AND source_id=%s AND actor_id=%s FOR UPDATE",
                           (tenant, source_id, target)).fetchone()
        if value["expected_version"] != (row[0] if row else 0):
            raise InventoryFault(409, "conflict")
        next_version = value["expected_version"]+1
        if next_version>2147483647:
            raise InventoryFault(409, "conflict")
        if row:
            conn.execute("UPDATE qascp.inventory_acl SET permissions=%s,active=%s,version=%s WHERE tenant_id=%s AND source_id=%s AND actor_id=%s",
                         (value["permissions"], value["active"], next_version, tenant, source_id, target))
        else:
            inserted = conn.execute("INSERT INTO qascp.inventory_acl VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING version",
                                    (tenant, source_id, target, value["permissions"], value["active"], next_version)).fetchone()
            if not inserted:
                raise InventoryFault(409, "conflict")
        return {"schema_version": "0.1", "source_id": source_id, "actor_id": target, "permissions": value["permissions"],
                "active": value["active"], "version": next_version}

    @staticmethod
    def snapshot(conn, tenant, resource_id):
        row = conn.execute("SELECT b.source_id::text,b.source_record_id,r.resource_kind,r.version "
                           "FROM qascp.resource_registry r JOIN qascp.source_binding b USING(tenant_id,resource_id,resource_kind) "
                           "WHERE r.tenant_id=%s AND r.resource_id=%s FOR SHARE OF r", (tenant, resource_id)).fetchone()
        if not row:
            raise InventoryFault(404, "not_found")
        if row[2] == "asset":
            data = conn.execute("SELECT asset_kind,display_name,classification,criticality FROM qascp.asset_record WHERE tenant_id=%s AND resource_id=%s",
                                (tenant, resource_id)).fetchone()
            names = ("asset_kind", "display_name", "classification", "criticality")
        else:
            data = conn.execute("SELECT identity_kind,issuer,subject,display_name,status FROM qascp.identity_record WHERE tenant_id=%s AND resource_id=%s",
                                (tenant, resource_id)).fetchone()
            names = ("identity_kind", "issuer", "subject", "display_name", "status")
        if data is None:
            raise RuntimeError("Inventory integrity failure")
        return {"schema_version": "0.1", "resource_id": resource_id, "source_id": row[0], "source_record_id": row[1],
                "version": row[3], "resource": {"resource_kind": row[2], **dict(zip(names, data))}}

    def create(self, conn, tenant, actor, source_id, value):
        self.source(conn, tenant, source_id, actor, "write", mutation=True)
        resource_id, data = str(uuid4()), value["resource"]
        bound = conn.execute("INSERT INTO qascp.source_binding VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING resource_id",
                             (tenant, source_id, value["source_record_id"], resource_id, data["resource_kind"])).fetchone()
        if not bound:
            raise InventoryFault(409, "conflict")
        conn.execute("INSERT INTO qascp.resource_registry VALUES (%s,%s,%s,1)", (tenant, resource_id, data["resource_kind"]))
        if data["resource_kind"] == "asset":
            conn.execute("INSERT INTO qascp.asset_record VALUES (%s,%s,'asset',%s,%s,%s,%s)",
                         (tenant, resource_id, data["asset_kind"], data["display_name"], data["classification"], data["criticality"]))
        else:
            conn.execute("INSERT INTO qascp.identity_record VALUES (%s,%s,'identity',%s,%s,%s,%s,%s)",
                         (tenant, resource_id, data["identity_kind"], data["issuer"], data["subject"], data["display_name"], data["status"]))
        return self.snapshot(conn, tenant, resource_id)

    def read(self, conn, tenant, actor, resource_id):
        bound = conn.execute("SELECT source_id::text FROM qascp.source_binding WHERE tenant_id=%s AND resource_id=%s", (tenant, resource_id)).fetchone()
        if not bound:
            raise InventoryFault(404, "not_found")
        self.source(conn, tenant, bound[0], actor)
        return self.snapshot(conn, tenant, resource_id)

    def update(self, conn, tenant, actor, resource_id, value):
        bound = conn.execute("SELECT source_id::text FROM qascp.source_binding WHERE tenant_id=%s AND resource_id=%s", (tenant, resource_id)).fetchone()
        if not bound:
            raise InventoryFault(404, "not_found")
        self.source(conn, tenant, bound[0], actor, "write", mutation=True)
        conn.execute("SELECT version FROM qascp.resource_registry WHERE tenant_id=%s AND resource_id=%s FOR UPDATE", (tenant, resource_id)).fetchone()
        before = self.snapshot(conn, tenant, resource_id)
        data = value["resource"]
        immutable = ("resource_kind", "asset_kind") if before["resource"]["resource_kind"] == "asset" else ("resource_kind", "identity_kind", "issuer", "subject")
        if before["version"] != value["expected_version"] or before["version"]>=2147483647 or any(data.get(k) != before["resource"][k] for k in immutable):
            raise InventoryFault(409, "conflict")
        if data["resource_kind"] == "asset":
            conn.execute("UPDATE qascp.asset_record SET display_name=%s,classification=%s,criticality=%s WHERE tenant_id=%s AND resource_id=%s",
                         (data["display_name"], data["classification"], data["criticality"], tenant, resource_id))
        else:
            conn.execute("UPDATE qascp.identity_record SET display_name=%s,status=%s WHERE tenant_id=%s AND resource_id=%s",
                         (data["display_name"], data["status"], tenant, resource_id))
        conn.execute("UPDATE qascp.resource_registry SET version=version+1 WHERE tenant_id=%s AND resource_id=%s", (tenant, resource_id))
        return self.snapshot(conn, tenant, resource_id)

    def page(self, conn, tenant, actor, source_id, limit, after):
        self.source(conn, tenant, source_id, actor)
        rows = conn.execute("SELECT resource_id::text FROM qascp.source_binding WHERE tenant_id=%s AND source_id=%s "
                            "AND resource_id>%s::uuid ORDER BY resource_id LIMIT %s", (tenant, source_id, after, limit+1)).fetchall()
        return {"schema_version": "0.1", "items": [self.snapshot(conn, tenant, r[0]) for r in rows[:limit]],
                "next_after": rows[limit-1][0] if len(rows)>limit else None}
