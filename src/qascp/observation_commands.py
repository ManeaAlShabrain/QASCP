"""Original validator for the preserved external-observation1.0 request."""
from datetime import datetime
from uuid import UUID
import re


def text(value, low, high):
    if type(value) is not str or not low <= len(value) <= high:
        raise ValueError("Invalid string")
    value.encode("utf-8", errors="strict")
    return value


def observation(value):
    required={"schema_version","connector_id","source_event_id","observed_at","event_type","resources"}
    optional={"corrects_source_event_id","original_evidence_claim"}
    if type(value) is not dict or not required<=value.keys() or value.keys()-required-optional:
        raise ValueError("Invalid observation fields")
    if value["schema_version"]!="1.0":
        raise ValueError("Invalid version")
    identifier=text(value["connector_id"],36,36)
    if any(identifier[i]!="-" for i in (8,13,18,23)):
        raise ValueError("Invalid connector UUID")
    connector=str(UUID(identifier))
    text(value["source_event_id"],1,256)
    stamp=text(value["observed_at"],1,1048576)
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:[Zz]|[+-][0-9]{2}:[0-9]{2})",stamp) is None:
        raise ValueError("Invalid RFC3339 time")
    datetime.fromisoformat(stamp.upper())  # Validate; retain original precision/offset in the envelope.
    if stamp[-1] not in "Zz" and int(stamp[-2:])>59:
        raise ValueError("Invalid offset minutes")
    if re.fullmatch(r"[a-z][a-z0-9_.-]+",text(value["event_type"],2,128)) is None:
        raise ValueError("Invalid event type")
    resources=value["resources"]
    if type(resources) is not list or not 1<=len(resources)<=100:
        raise ValueError("Invalid resources")
    seen=set()
    for resource in resources:
        if type(resource) is not dict or set(resource)!={"kind","source_id"}:
            raise ValueError("Invalid source reference")
        kind=resource["kind"]
        if kind not in ("asset","identity","finding","ai_system"):
            raise ValueError("Invalid resource kind")
        key=(kind,text(resource["source_id"],1,256))
        if key in seen:
            raise ValueError("Duplicate source reference")
        seen.add(key)
    if "corrects_source_event_id" in value:
        text(value["corrects_source_event_id"],1,256)
    if "original_evidence_claim" in value:
        claim=value["original_evidence_claim"]
        if type(claim) is not dict or set(claim)!={"authorized_reference","claimed_sha256"}:
            raise ValueError("Invalid evidence claim")
        text(claim["authorized_reference"],1,2048)
        if re.fullmatch(r"[a-f0-9]{64}",text(claim["claimed_sha256"],64,64)) is None:
            raise ValueError("Invalid claimed digest")
    return {**value,"connector_id":connector}
