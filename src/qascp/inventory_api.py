"""Strict separately versioned manual-inventory HTTPS operations."""

import asyncio
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .config import strict_json, uuid_text
from .database import AccessDenied
from .identity import IdentityError
from .inventory import Inventory, InventoryFault, fields, resource, text, version


def install_inventory_routes(app, oidc, tenancy, error):
    inventory = Inventory(tenancy)

    async def auth(request, *, body=False, page=False):
        tokens = request.headers.getlist("authorization")
        selectors = request.headers.getlist("x-tenant-id")
        if len(tokens) != 1 or not tokens[0].startswith("Bearer "):
            raise InventoryFault(401, "unauthorized")
        try:
            identity = await run_in_threadpool(oidc.verify, tokens[0][7:])
        except IdentityError:
            raise InventoryFault(401, "unauthorized") from None
        if len(selectors) != 1:
            raise ValueError("Tenant selector required")
        tenant = uuid_text(selectors[0])
        if request.headers.get("transfer-encoding"):
            raise ValueError("Chunked requests unsupported by this profile")
        if not page and request.url.query:
            raise ValueError("Unexpected query")
        if not body and request.headers.get("content-length", "0") != "0":
            raise ValueError("Unexpected body")
        return tenant, identity

    async def body(request):
        lengths = request.headers.getlist("content-length")
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit():
            raise ValueError("Content length required")
        if not 1 <= int(lengths[0]) <= 16384:
            raise InventoryFault(413, "payload_too_large")
        if request.headers.get("content-type", "").lower() not in ("application/json", "application/json; charset=utf-8"):
            raise ValueError("JSON content type required")
        raw = bytearray()
        async with asyncio.timeout(3):
            async for part in request.stream():
                raw.extend(part)
                if len(raw)>16384:
                    raise InventoryFault(413, "payload_too_large")
        if len(raw) != int(lengths[0]):
            raise ValueError("Body length mismatch")
        value = strict_json(raw)
        if not isinstance(value, dict) or value.get("schema_version") != "0.1":
            raise ValueError("Inventory schema version required")
        return value

    async def invoke(request, permission, action, target_type, target, callback, payload=None, status=200):
        tenant, identity = request.state.inventory_identity
        result = await run_in_threadpool(inventory.run, tenant, identity, permission, action, target_type, target,
                                         request.state.correlation, lambda c, a: callback(c, a, tenant), payload)
        return JSONResponse({**result, "correlation_id": request.state.correlation}, status_code=status)

    async def dispatch(request, operation):
        try:
            return await operation()
        except InventoryFault as exc:
            return error(request, exc.status, exc.code)
        except AccessDenied:
            return error(request, 403, "forbidden")
        except (ValueError, TypeError, KeyError, RecursionError, UnicodeError):
            return error(request, 400, "invalid_request")

    def page_parameters(request):
        values = request.query_params
        if set(values)-{"limit", "after"} or any(len(values.getlist(k)) != 1 for k in values):
            raise ValueError("Invalid page selectors")
        limit = values.get("limit", "50")
        if not limit.isascii() or not limit.isdigit() or not 1 <= int(limit) <= 50:
            raise ValueError("Invalid page size")
        return int(limit), uuid_text(values.get("after", "00000000-0000-0000-0000-000000000000"))

    @app.post("/api/v2/inventory/sources")
    async def source_create(request: Request):
        async def operation():
            request.state.inventory_identity = await auth(request, body=True)
            value = await body(request)
            fields(value, ("schema_version", "display_name"))
            text(value["display_name"])
            source_id = str(uuid4())
            return await invoke(request, "inventory:admin", "inventory.source.create", "inventory_source", source_id,
                                lambda c,a,t: inventory.create_source(c,t,a,source_id,value["display_name"]), value, 201)
        return await dispatch(request, operation)

    @app.get("/api/v2/inventory/sources")
    async def source_list(request: Request):
        async def operation():
            request.state.inventory_identity = await auth(request, page=True)
            limit, after = page_parameters(request)
            tenant = request.state.inventory_identity[0]
            return await invoke(request, "inventory:read", "inventory.sources.read", "tenant", tenant,
                                lambda c,a,t: inventory.sources(c,t,a,limit,after))
        return await dispatch(request, operation)

    @app.put("/api/v2/inventory/sources/{source_id}")
    async def source_update(request: Request, source_id: str):
        async def operation():
            request.state.inventory_identity = await auth(request, body=True)
            uuid_text(source_id)
            value = await body(request)
            fields(value, ("schema_version", "expected_version", "display_name", "active"))
            version(value["expected_version"])
            text(value["display_name"])
            if type(value["active"]) is not bool:
                raise ValueError("Boolean active required")
            return await invoke(request, "inventory:admin", "inventory.source.update", "inventory_source", source_id,
                                lambda c,a,t: inventory.update_source(c,t,a,source_id,value), value)
        return await dispatch(request, operation)

    @app.put("/api/v2/inventory/sources/{source_id}/access/{actor_id}")
    async def access_update(request: Request, source_id: str, actor_id: str):
        async def operation():
            request.state.inventory_identity = await auth(request, body=True)
            uuid_text(source_id)
            uuid_text(actor_id)
            value = await body(request)
            fields(value, ("schema_version", "expected_version", "permissions", "active"))
            version(value["expected_version"], 0)
            permissions = value["permissions"]
            if (type(value["active"]) is not bool or not isinstance(permissions, list) or len(permissions)>2
                    or any(p not in ("read", "write") for p in permissions) or len(set(permissions)) != len(permissions)
                    or ("write" in permissions and "read" not in permissions)):
                raise ValueError("Invalid source permissions")
            return await invoke(request, "inventory:admin", "inventory.access.update", "source_access", source_id+":"+actor_id,
                                lambda c,a,t: inventory.access(c,t,a,source_id,actor_id,value), value)
        return await dispatch(request, operation)

    @app.post("/api/v2/inventory/sources/{source_id}/resources")
    async def resource_create(request: Request, source_id: str):
        async def operation():
            request.state.inventory_identity = await auth(request, body=True)
            uuid_text(source_id)
            value = await body(request)
            fields(value, ("schema_version", "source_record_id", "resource"))
            text(value["source_record_id"], source_key=True)
            resource(value["resource"])
            return await invoke(request, "inventory:write", "inventory.resource.create", "inventory_source", source_id,
                                lambda c,a,t: inventory.create(c,t,a,source_id,value), value, 201)
        return await dispatch(request, operation)

    @app.get("/api/v2/inventory/sources/{source_id}/resources")
    async def resource_list(request: Request, source_id: str):
        async def operation():
            request.state.inventory_identity = await auth(request, page=True)
            uuid_text(source_id)
            limit, after = page_parameters(request)
            return await invoke(request, "inventory:read", "inventory.resources.read", "inventory_source", source_id,
                                lambda c,a,t: inventory.page(c,t,a,source_id,limit,after))
        return await dispatch(request, operation)

    @app.get("/api/v2/inventory/resources/{resource_id}")
    async def resource_read(request: Request, resource_id: str):
        async def operation():
            request.state.inventory_identity = await auth(request)
            uuid_text(resource_id)
            return await invoke(request, "inventory:read", "inventory.resource.read", "resource", resource_id,
                                lambda c,a,t: inventory.read(c,t,a,resource_id))
        return await dispatch(request, operation)

    @app.put("/api/v2/inventory/resources/{resource_id}")
    async def resource_update(request: Request, resource_id: str):
        async def operation():
            request.state.inventory_identity = await auth(request, body=True)
            uuid_text(resource_id)
            value = await body(request)
            fields(value, ("schema_version", "expected_version", "resource"))
            version(value["expected_version"])
            resource(value["resource"])
            return await invoke(request, "inventory:write", "inventory.resource.update", "resource", resource_id,
                                lambda c,a,t: inventory.update(c,t,a,resource_id,value), value)
        return await dispatch(request, operation)
