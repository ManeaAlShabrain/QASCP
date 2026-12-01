"""Bounded original manual statements and opaque graph query parsing."""
from datetime import datetime, timezone
import math
import re
from .graph_core import Query, uuid

def utc(value):
    if type(value) is not str or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z",value) is None:
        raise ValueError("UTC-Z instant required")
    result=datetime.fromisoformat(value)
    if result.tzinfo != timezone.utc:
        raise ValueError("UTC-Z instant required")
    return result

def manual_claim(value):
    required={"schema_version","source_id","source_claim_id","source_resource_id","target_resource_id",
              "relation","confidence","observed_at","valid_from"}
    if type(value) is not dict or not required<=set(value) or set(value)-required-{"qualifier","valid_to"}:
        raise ValueError("Invalid claim fields")
    if value["schema_version"]!="0.1":
        raise ValueError("Manual claim version required")
    for name in ("source_id","source_resource_id","target_resource_id"):
        uuid(value[name])
    if type(value["source_claim_id"]) is not str or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,255}",value["source_claim_id"]) is None:
        raise ValueError("Exact bounded source claim key required")
    relation=value["relation"]
    if relation not in ("owns","runs_as","accesses"):
        raise ValueError("Unsupported relationship")
    if relation=="accesses":
        if value.get("qualifier") not in ("entitlement","observed_use"):
            raise ValueError("Explicit qualifier required")
    elif "qualifier" in value:
        raise ValueError("Unexpected qualifier")
    confidence=value["confidence"]
    if type(confidence) not in (int,float) or not math.isfinite(confidence) or not 0<=confidence<=1:
        raise ValueError("Finite explicit confidence required")
    observed,start=utc(value["observed_at"]),utc(value["valid_from"])
    end=utc(value["valid_to"]) if "valid_to" in value else None
    if end is not None and end<=start:
        raise ValueError("Nonempty half-open validity required")
    return {**value,"observed_at":observed,"valid_from":start,"valid_to":end}

def query(root_id,pairs):
    values={}
    for key,value in pairs:
        if key in values or key not in ("depth","limit","direction","cursor"):
            raise ValueError("Invalid or unsupported selector")
        values[key]=value
    def number(name,default,maximum):
        value=values.get(name,str(default))
        if type(value) is not str or not 1<=len(value)<=3 or not value.isascii() or not value.isdigit() or not 1<=int(value)<=maximum:
            raise ValueError("Invalid bounded selector")
        return int(value)
    result=Query(root_id,depth=number("depth",1,2),limit=number("limit",100,200),direction=values.get("direction","both"))
    token=values.get("cursor")
    if token is not None:
        split_cursor(token)
    return result,token

def split_cursor(token):
    if type(token) is not str or not 1<=len(token)<=4096 or not token.isascii() or any(ord(c)<=32 or ord(c)==127 for c in token):
        raise ValueError("Invalid opaque cursor")
    parts=token.split("~")
    if len(parts)!=2 or not parts[1]:
        raise ValueError("Invalid opaque cursor")
    uuid(parts[0])
    return parts[0],parts[1]
