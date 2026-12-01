"""Selected OpenAPI0.2 observation intake; no evidence retrieval or projection."""
import asyncio
import hashlib
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from .config import strict_json,uuid_text
from .database import AccessDenied
from .identity import IdentityError
from .observation_commands import observation
from .observation_intake import Intake,IntakeFault


def install_observation_routes(app,oidc,tenancy):
    intake=Intake(tenancy)
    def error(request,status,code):
        messages={400:"Invalid request.",401:"Authentication required.",403:"Access denied.",
                  409:"Reconcile the source key.",413:"Entity exceeds the supported bound.",
                  422:"Invalid observation.",429:"Intake capacity unavailable.",503:"Required service or audit unavailable."}
        return JSONResponse({"code":code,"message":messages[status],"correlation_id":request.state.correlation},
                            status_code=status,headers={"WWW-Authenticate":"Bearer"} if status==401 else None)
    @app.post("/api/v2/observations")
    async def accept(request:Request):
        try:
            auth=request.headers.getlist("authorization")
            if len(auth)!=1 or not auth[0].startswith("Bearer "):
                raise IntakeFault(401,"unauthorized")
            identity=await run_in_threadpool(oidc.verify_connector,auth[0][7:])
            selectors=request.headers.getlist("x-tenant-id")
            if len(selectors)!=1 or request.url.query:
                raise IntakeFault(400,"invalid_request")
            try:
                tenant=uuid_text(selectors[0])
            except ValueError:
                raise IntakeFault(400,"invalid_request") from None
            lengths=request.headers.getlist("content-length")
            transfer=request.headers.getlist("transfer-encoding")
            types=request.headers.getlist("content-type")
            encodings=request.headers.getlist("content-encoding")
            media=[part.strip().lower() for part in types[0].split(";")] if len(types)==1 else []
            if (len(lengths)>1 or len(transfer)>1 or (lengths and transfer)
                    or (transfer and transfer[0].lower()!="chunked")
                    or len(encodings)>1 or (encodings and encodings[0].lower()!="identity")
                    or not media or media[0]!="application/json" or len(media)>2
                    or (len(media)==2 and media[1] not in ("charset=utf-8",'charset="utf-8"'))):
                raise IntakeFault(400,"invalid_request")
            expected=None
            if lengths:
                if len(lengths[0])>10 or not lengths[0].isascii() or not lengths[0].isdigit():
                    raise IntakeFault(400,"invalid_request")
                expected=int(lengths[0])
                if expected>1048576:
                    raise IntakeFault(413,"payload_too_large")
            raw=bytearray()
            async with asyncio.timeout(3):
                async for chunk in request.stream():
                    if len(raw)+len(chunk)>1048576:
                        raise IntakeFault(413,"payload_too_large")
                    raw.extend(chunk)
            if expected is not None and len(raw)!=expected:
                raise IntakeFault(400,"invalid_request")
            raw=bytes(raw)
            received_digest=hashlib.sha256(raw).hexdigest()
            value=observation(strict_json(raw))
        except IdentityError:
            return error(request,401,"unauthorized")
        except IntakeFault as exc:
            return error(request,exc.status,exc.code)
        except (ValueError,TypeError,KeyError,UnicodeError,RecursionError,OverflowError):
            return error(request,422,"invalid_observation")
        except Exception:
            return error(request,503,"service_unavailable")
        try:
            result=await run_in_threadpool(intake.accept,tenant,identity,value,raw,request.state.correlation,received_digest)
            return JSONResponse(result,status_code=200 if result["disposition"]=="duplicate" else 201)
        except AccessDenied:
            return error(request,403,"forbidden")
        except IntakeFault as exc:
            return error(request,exc.status,exc.code)
        except Exception:
            return error(request,503,"service_unavailable")
