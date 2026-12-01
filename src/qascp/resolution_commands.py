"""Bounded original human declarations; source strings are not identity proof."""
import hashlib
import json
from uuid import UUID


def bindings(value):
    if type(value) is not dict or set(value)!={"schema_version","bindings"} or value["schema_version"]!="0.1":
        raise ValueError("Invalid resolution fields")
    items=value["bindings"]
    if type(items) is not list or not 1<=len(items)<=100:
        raise ValueError("Complete bounded bindings required")
    seen,result=set(),[]
    for item in items:
        if type(item) is not dict or set(item)!={"kind","source_id","resource_id"}:
            raise ValueError("Invalid binding")
        kind,source=item["kind"],item["source_id"]
        if kind not in ("asset","identity") or type(source) is not str or not 1<=len(source)<=256:
            raise ValueError("Unsupported binding")
        source.encode("utf-8",errors="strict")
        resource=item["resource_id"]
        if type(resource) is not str or str(UUID(resource))!=resource:
            raise ValueError("Canonical resource UUID required")
        key=(kind,source)
        if key in seen:
            raise ValueError("Duplicate source reference")
        seen.add(key)
        result.append({"kind":kind,"source_id":source,"resource_id":item["resource_id"]})
    return sorted(result,key=lambda item:(item["kind"],item["source_id"].encode("utf-8")))


def digest(items):
    return hashlib.sha256(json.dumps(items,sort_keys=True,ensure_ascii=True,separators=(",",":")).encode()).hexdigest()
