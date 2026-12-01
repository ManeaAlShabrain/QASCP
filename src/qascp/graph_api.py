"""Bounded human manual claims and current-only graph0.2 HTTPS operations."""
import asyncio
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from .config import strict_json,uuid_text
from .database import AccessDenied
from .graph_commands import manual_claim,query
from .graph_service import Graph,GraphFault
from .identity import IdentityError

def install_graph_routes(app,oidc,tenancy):
    graph=Graph(tenancy)
    def error(request,status,code):
        messages={400:"Invalid request.",401:"Authentication required.",403:"Access denied.",
                  404:"Resource unavailable.",409:"Restart or reconcile the request.",
                  413:"Request size exceeds the supported bound.",429:"Request capacity unavailable.",
                  503:"Required service or audit unavailable."}
        headers={"WWW-Authenticate":"Bearer"} if status==401 else None
        return JSONResponse({"code":code,"message":messages[status],"correlation_id":request.state.correlation},
                            status_code=status,headers=headers)
    async def authenticate(request,writing=False):
        auth=request.headers.getlist("authorization")
        if len(auth)!=1 or not auth[0].startswith("Bearer "):
            raise GraphFault(401,"unauthorized")
        try:
            identity=await run_in_threadpool(oidc.verify,auth[0][7:])
        except IdentityError:
            raise GraphFault(401,"unauthorized") from None
        selectors=request.headers.getlist("x-tenant-id")
        if len(selectors)!=1:
            raise ValueError("One tenant selector required")
        tenant=uuid_text(selectors[0])
        lengths=request.headers.getlist("content-length")
        if request.headers.get("transfer-encoding") or len(lengths)>1:
            raise ValueError("Unsupported transfer metadata")
        if writing:
            if request.url.query or len(lengths)!=1 or not lengths[0].isascii() or not lengths[0].isdigit():
                raise ValueError("Bounded entity length required")
            if not 1<=int(lengths[0])<=16384:
                raise GraphFault(413,"payload_too_large")
        elif lengths and lengths[0]!="0":
            raise ValueError("Unexpected body")
        return tenant,identity
    async def entity(request):
        if request.headers.get("content-type","").lower() not in ("application/json","application/json; charset=utf-8"):
            raise ValueError("JSON entity required")
        raw=bytearray()
        async with asyncio.timeout(3):
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw)>16384:
                    raise GraphFault(413,"payload_too_large")
        if len(raw)!=int(request.headers["content-length"]):
            raise ValueError("Entity length mismatch")
        return bytes(raw)
    async def invoke(request,method,*args):
        try:
            return await run_in_threadpool(method,*args)
        except AccessDenied:
            return error(request,403,"forbidden")
        except GraphFault as exc:
            return error(request,exc.status,exc.code)
        except Exception:
            return error(request,503,"service_unavailable")
    @app.post("/api/v2/graph/manual-claims")
    async def assert_claim(request:Request):
        try:
            tenant,identity=await authenticate(request,writing=True)
            raw=await entity(request)
            value=manual_claim(strict_json(raw))
        except GraphFault as exc:
            return error(request,exc.status,exc.code)
        except (ValueError,TypeError,KeyError,UnicodeError,RecursionError,OverflowError):
            return error(request,400,"invalid_request")
        except Exception:
            return error(request,503,"service_unavailable")
        result=await invoke(request,graph.assert_manual,tenant,identity,value,raw,request.state.correlation)
        if isinstance(result,JSONResponse):
            return result
        return JSONResponse(result,status_code=200 if result["replayed"] else 201)
    @app.get("/api/v2/graph/nodes/{node_id}/neighbors")
    async def neighbors(request:Request,node_id:str):
        try:
            tenant,identity=await authenticate(request)
            selected,cursor=query(node_id,request.query_params.multi_items())
        except GraphFault as exc:
            return error(request,exc.status,exc.code)
        except (ValueError,TypeError,KeyError,UnicodeError,RecursionError,OverflowError):
            return error(request,400,"invalid_request")
        except Exception:
            return error(request,503,"service_unavailable")
        result=await invoke(request,graph.read,tenant,identity,selected,cursor,request.state.correlation)
        return result if isinstance(result,JSONResponse) else JSONResponse(result)
