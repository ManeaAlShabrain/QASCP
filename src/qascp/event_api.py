"""Separate event-materialization0.1; current-authorized T2 domain records."""
import asyncio
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from .config import strict_json,uuid_text
from .database import AccessDenied
from .identity import IdentityError
from .observation_resolution import ResolutionFault
from .event_materialization import Events
from .event_commands import command


def install_event_routes(app,oidc,tenancy):
    service=Events(tenancy)
    def error(request,status,code):
        messages={400:"Invalid request.",401:"Authentication required.",403:"Access denied.",404:"Resource unavailable.",
                  409:"References require resolution or reconciliation.",413:"Entity exceeds supported bound.",
                  422:"Invalid event materialization request.",429:"Resource capacity unavailable.",503:"Required service or audit unavailable."}
        return JSONResponse({"code":code,"message":messages[status],"correlation_id":request.state.correlation},
                            status_code=status,headers={"WWW-Authenticate":"Bearer"} if status==401 else None)
    async def authorize(request,observation_id):
        auth=request.headers.getlist("authorization")
        if len(auth)!=1 or not auth[0].startswith("Bearer "):
            raise ResolutionFault(401,"unauthorized")
        identity=await run_in_threadpool(oidc.verify,auth[0][7:])
        selectors=request.headers.getlist("x-tenant-id")
        if len(selectors)!=1 or request.url.query:
            raise ResolutionFault(400,"invalid_request")
        try:
            return uuid_text(selectors[0]),identity,uuid_text(observation_id)
        except ValueError:
            raise ResolutionFault(400,"invalid_request") from None
    async def invoke(request,observation_id,writing):
        try:
            tenant,identity,observation=await authorize(request,observation_id)
            lengths=request.headers.getlist("content-length")
            if request.headers.get("transfer-encoding") or len(lengths)>1 or request.headers.get("content-encoding"):
                raise ResolutionFault(400,"invalid_request")
            items=None
            if writing:
                if len(lengths)!=1 or len(lengths[0])>10 or not lengths[0].isascii() or not lengths[0].isdigit():
                    raise ResolutionFault(400,"invalid_request")
                if not 1<=int(lengths[0])<=4096:
                    raise ResolutionFault(413,"payload_too_large")
                types=request.headers.getlist("content-type")
                media=[v.strip().lower() for v in types[0].split(";")] if len(types)==1 else []
                if not media or media[0]!="application/json" or len(media)>2 or (len(media)==2 and media[1] not in ("charset=utf-8",'charset="utf-8"')):
                    raise ResolutionFault(400,"invalid_request")
                raw=bytearray()
                async with asyncio.timeout(3):
                    async for chunk in request.stream():
                        if len(raw)+len(chunk)>4096:
                            raise ResolutionFault(413,"payload_too_large")
                        raw.extend(chunk)
                if len(raw)!=int(lengths[0]):
                    raise ResolutionFault(400,"invalid_request")
                items=command(strict_json(bytes(raw)))
            elif lengths and lengths[0]!="0":
                raise ResolutionFault(400,"invalid_request")
            try:
                response,created=await run_in_threadpool(service.run,tenant,identity,observation,request.state.correlation,items)
            except AccessDenied:
                return error(request,403,"forbidden")
            except ResolutionFault as exc:
                return error(request,exc.status,exc.code)
            except Exception:
                return error(request,503,"service_unavailable")
            return JSONResponse(response,status_code=201 if created else 200)
        except IdentityError:
            return error(request,401,"unauthorized")
        except AccessDenied:
            return error(request,403,"forbidden")
        except ResolutionFault as exc:
            return error(request,exc.status,exc.code)
        except (ValueError,TypeError,KeyError,UnicodeError,RecursionError,OverflowError):
            return error(request,422,"invalid_command")
        except Exception:
            return error(request,503,"service_unavailable")
    @app.post("/api/v2/observations/{observation_id}/event")
    async def write(request:Request,observation_id:str):
        return await invoke(request,observation_id,True)
    @app.get("/api/v2/observations/{observation_id}/event")
    async def read(request:Request,observation_id:str):
        return await invoke(request,observation_id,False)
