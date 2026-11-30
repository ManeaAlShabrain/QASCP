"""Process-local HMAC cursor primitive; no key persistence or public endpoint.

Keys come from server entropy only. Restart discards keys and invalidates tokens.
Database/current resource authorization and snapshot quotas are adapter duties.
"""

import base64
from dataclasses import asdict
import hashlib
import hmac
import json
import secrets
import threading
import time

from .graph_core import GraphError, GraphUnavailable, Query, Scope, Snapshot, uuid


class CursorKeys:
    def __init__(self, *, clock=time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._keys = {}
        self._active = None
        self._rotate()

    def _rotate(self):
        now = self._clock()
        self._keys = {i: (k, made, until) for i,(k,made,until) in self._keys.items() if until > now}
        if self._active in self._keys:
            key, made, _ = self._keys[self._active]
            self._keys = {self._active: (key, made, now+300)}
        else:
            self._keys = {}
        self._active = secrets.token_hex(16)
        self._keys[self._active] = (secrets.token_bytes(32), now, float("inf"))

    def rotate(self):
        """Retain the preceding key for at most300s; never extend older keys."""
        with self._lock:
            self._rotate()

    def revoke_all(self):
        """Immediate revocation; replacement is independent server entropy."""
        with self._lock:
            self._keys.clear()
            self._active = None
            self._rotate()

    @staticmethod
    def _binding(snapshot, query, scope):
        if type(snapshot) is not Snapshot or type(query) is not Query or type(scope) is not Scope or snapshot.scope != scope:
            raise GraphUnavailable("Cursor unavailable")
        return {"scope": asdict(scope), "snapshot": snapshot.snapshot_id, "generation": snapshot.generation_id,
                "commit": snapshot.commit_position, "cutoff": snapshot.knowledge_cutoff.isoformat(),
                "valid_at": snapshot.valid_at.isoformat(), "expires": snapshot.expires_at.timestamp(), "query": asdict(query)}

    def issue(self, snapshot, query, current_scope, last):
        binding = self._binding(snapshot, query, current_scope)
        if type(last) is not tuple or len(last)!=2 or type(last[0]) is not int or not 1 <= last[0] <= query.depth:
            raise GraphError("Invalid final ordering key")
        uuid(last[1])
        with self._lock:
            now = self._clock()
            if not snapshot.knowledge_cutoff.timestamp() <= now < binding["expires"]:
                raise GraphUnavailable("Cursor unavailable")
            if now-self._keys[self._active][1] >= 86400:
                self._rotate()
            key_id = self._active
            payload = {"v": "0.2", **binding, "issued": now, "last": list(last)}
            raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
            encoded = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
            message = key_id+"."+encoded
            signature = hmac.new(self._keys[key_id][0], message.encode(), hashlib.sha256).hexdigest()
            token = message+"."+signature
            if len(token)>4096:
                raise GraphError("Cursor bound exceeded")
            return token

    def verify(self, token, snapshot, query, current_scope):
        """Authenticate bytes before parsing; require exact fresh adapter binding."""
        binding = self._binding(snapshot, query, current_scope)
        try:
            if type(token) is not str or not token.isascii() or not 1 <= len(token)<=4096:
                raise ValueError()
            key_id, encoded, signature = token.split(".")
            with self._lock:
                now = self._clock()
                key, made, until = self._keys[key_id]
                if now < made or now >= until or now-made >= 86700:
                    raise ValueError()
                expected = hmac.new(key, (key_id+"."+encoded).encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature, expected):
                raise ValueError()
            raw = base64.b64decode(encoded+"="*(-len(encoded)%4), altchars=b"-_", validate=True)
            if base64.urlsafe_b64encode(raw).rstrip(b"=").decode()!=encoded:
                raise ValueError()
            value = json.loads(raw)
            if set(value)!=set(binding)|{"v", "issued", "last"} or value["v"]!="0.2":
                raise ValueError()
            if any(value[k]!=v for k,v in binding.items()):
                raise ValueError()
            issued = value["issued"]
            if type(issued) not in (int,float) or not snapshot.knowledge_cutoff.timestamp() <= issued <= now < binding["expires"] or now-issued>=300:
                raise ValueError()
            last = value["last"]
            if type(last) is not list or len(last)!=2 or type(last[0]) is not int or not 1 <= last[0]<=query.depth:
                raise ValueError()
            uuid(last[1])
            return tuple(last)
        except (ValueError, KeyError, TypeError, UnicodeError, OverflowError):
            raise GraphUnavailable("Cursor unavailable") from None
