"""Original bounded internal snapshot encoding; not an external API contract."""

from dataclasses import asdict, fields
from datetime import datetime
import json

from .graph_core import Edge, GraphBudgetExceeded, GraphError, Node, Scope, Snapshot


MAX_BYTES = 16 * 1024 * 1024


def _time(value):
    if type(value) is not str or not value.endswith("Z"):
        raise GraphError("Invalid stored instant")
    result = datetime.fromisoformat(value)
    if result.isoformat().replace("+00:00", "Z") != value:
        raise GraphError("Invalid stored instant")
    return result


def _object(value, expected):
    if type(value) is not dict or set(value) != set(expected):
        raise GraphError("Invalid stored fields")
    return value


def encode(snapshot):
    if type(snapshot) is not Snapshot:
        raise GraphError("Typed snapshot required")
    def default(value):
        if type(value) is datetime:
            return value.isoformat().replace("+00:00", "Z")
        raise GraphError("Unsupported stored value")
    raw = json.dumps({"storage_version": "0.1", **asdict(snapshot)}, default=default,
                     sort_keys=True, separators=(",", ":"), allow_nan=False)
    if len(raw.encode("utf-8")) > MAX_BYTES:
        raise GraphBudgetExceeded("Stored snapshot budget exceeded")
    return raw


def decode(raw):
    if type(raw) is not str:
        raise GraphError("Stored JSON text required")
    if len(raw) > MAX_BYTES or len(raw.encode("utf-8")) > MAX_BYTES:
        raise GraphBudgetExceeded("Stored snapshot budget exceeded")
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise GraphError("Duplicate stored field")
            value[key] = item
        return value
    try:
        value = json.loads(raw, object_pairs_hook=unique,
                           parse_constant=lambda _: (_ for _ in ()).throw(GraphError("Nonfinite stored JSON")))
        _object(value, ["storage_version", *(f.name for f in fields(Snapshot))])
        if value.pop("storage_version") != "0.1":
            raise GraphError("Unsupported storage version")
        value["scope"] = Scope(**_object(value["scope"], (f.name for f in fields(Scope))))
        if type(value["nodes"]) is not list or type(value["edges"]) is not list:
            raise GraphError("Stored arrays required")
        if len(value["nodes"]) > 10001 or len(value["edges"]) > 50000:
            raise GraphBudgetExceeded("Stored snapshot input bound exceeded")
        value["nodes"] = tuple(Node(**_object(n, (f.name for f in fields(Node)))) for n in value["nodes"])
        edges = []
        for item in value["edges"]:
            item = _object(item, (f.name for f in fields(Edge)))
            for name in ("recorded_at", "valid_from", "valid_to"):
                if item[name] is not None or name != "valid_to":
                    item[name] = _time(item[name])
            edges.append(Edge(**item))
        value["edges"] = tuple(edges)
        for name in ("knowledge_cutoff", "valid_at", "expires_at"):
            value[name] = _time(value[name])
        return Snapshot(**value)
    except GraphError:
        raise
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError, UnicodeError):
        raise GraphError("Invalid stored snapshot") from None
