"""Corruption and resource-bound tests for original durable snapshot encoding."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import unittest

from src.qascp.graph_core import Edge, GraphBudgetExceeded, GraphError, Node, Scope, Snapshot
from src.qascp.graph_snapshot_codec import MAX_BYTES, decode, encode


def uid(i):
    return f"00000000-0000-4000-8000-{i:012x}"


class SnapshotCodecTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026,12,1,tzinfo=timezone.utc)
        self.scope = Scope(uid(1),uid(2),"membership-and-resource-policy1")
        nodes = (Node(uid(10),"asset"),Node(uid(11),"identity"))
        self.edge = Edge(uid(20),uid(11),uid(10),"accesses",uid(30),0.75,self.now,self.now,"observed_use")
        self.snapshot = Snapshot(self.scope,uid(3),uid(4),"commit-1",self.now,self.now,
                                 self.now+timedelta(seconds=300),nodes,(self.edge,))
        self.value = json.loads(encode(self.snapshot))

    def rejected(self, value):
        with self.assertRaises(GraphError):
            decode(json.dumps(value))

    def test_roundtrip_preserves_every_binding_parallel_claim_and_interval(self):
        edges = (self.edge,replace(self.edge,id=uid(21),qualifier="entitlement",valid_to=self.now+timedelta(seconds=5)))
        snapshot = replace(self.snapshot,edges=edges)
        self.assertEqual(decode(encode(snapshot)),snapshot)
        self.assertEqual(encode(decode(encode(snapshot))),encode(snapshot))

    def test_missing_extra_duplicate_and_unsupported_storage_fields_fail_closed(self):
        for field in self.value:
            value = dict(self.value)
            del value[field]
            self.rejected(value)
        self.rejected({**self.value,"unexpected":True})
        self.rejected({**self.value,"storage_version":"9.9"})
        raw = encode(self.snapshot)
        with self.assertRaises(GraphError):
            decode(raw[:-1]+',"storage_version":"0.1"}')
        for field in ("nodes","edges","scope"):
            value = json.loads(raw)
            target = value[field][0] if type(value[field]) is list else value[field]
            target["unexpected"] = True
            self.rejected(value)

    def test_unresolved_endpoints_wrong_types_and_nonfinite_confidence_fail_closed(self):
        for field, bad in (("confidence",True),("confidence",float("inf")),("confidence",1.5),
                           ("target_id",uid(999)),("qualifier","inferred_compromise")):
            value = json.loads(encode(self.snapshot))
            value["edges"][0][field] = bad
            self.rejected(value)
        self.rejected({**self.value,"nodes":{}})
        self.rejected({**self.value,"edges":None})

    def test_noncanonical_naive_and_historical_instants_are_rejected(self):
        for bad in ("2026-12-01T00:00:00", "2026-12-01T00:00:00+00:00", "not-a-date"):
            self.rejected({**self.value,"knowledge_cutoff":bad})
        self.rejected({**self.value,"valid_at":"2026-11-30T00:00:00Z"})
        self.rejected({**self.value,"expires_at":"2026-12-01T00:05:01Z"})

    def test_malformed_and_deep_json_never_return_partial_snapshots(self):
        for raw in ("", "null", "[]", "{", "["*1500+"0"+"]"*1500):
            with self.assertRaises(GraphError):
                decode(raw)
        with self.assertRaises(GraphError):
            encode(self.value)

    def test_byte_and_collection_limits_are_enforced_before_materialization(self):
        with self.assertRaises(GraphBudgetExceeded):
            decode(" "*(MAX_BYTES+1))
        self.rejected({**self.value,"nodes":[self.value["nodes"][0]]*10002})
        self.rejected({**self.value,"edges":[{}]*50001})

    def test_actual_dense_typed_input_cannot_bypass_encoded_byte_limit(self):
        dense = replace(self.snapshot,edges=tuple(replace(self.edge,id=uid(1000+i)) for i in range(50000)))
        with self.assertRaises(GraphBudgetExceeded):
            encode(dense)


if __name__ == "__main__":
    unittest.main()
