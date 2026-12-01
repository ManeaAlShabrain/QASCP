"""Original negative tests for manual statements and opaque graph selectors."""
import unittest
from src.qascp.graph_commands import manual_claim,query,split_cursor

def uid(i):
    return f"00000000-0000-4000-8000-{i:012x}"

class GraphCommandTests(unittest.TestCase):
    def setUp(self):
        self.value={"schema_version":"0.1","source_id":uid(1),"source_claim_id":"manual-claim:1",
                    "source_resource_id":uid(2),"target_resource_id":uid(3),"relation":"accesses",
                    "qualifier":"entitlement","confidence":0.4,"observed_at":"2026-12-01T00:00:00Z",
                    "valid_from":"2026-12-01T00:00:00Z"}
    def test_explicit_values_and_validity(self):
        value=manual_claim(self.value)
        self.assertEqual((value["source_claim_id"],value["qualifier"],value["confidence"]),("manual-claim:1","entitlement",0.4))
        self.assertIsNone(value["valid_to"])
    def test_authority_and_missing_fields(self):
        for field in ("tenant_id","actor_id","authorization_version","original_evidence_status","connector_id","replayed"):
            with self.assertRaises(ValueError):
                manual_claim({**self.value,field:uid(9)})
        for field in self.value:
            value=dict(self.value)
            del value[field]
            with self.assertRaises(ValueError):
                manual_claim(value)
    def test_confidence_qualifier_relation(self):
        for change in ({"confidence":True},{"confidence":float("nan")},{"confidence":float("inf")},
                       {"confidence":-0.01},{"confidence":1.01},{"qualifier":None},
                       {"qualifier":"compromised"},{"relation":"affects"},{"relation":"runs_as"}):
            with self.assertRaises(ValueError):
                manual_claim({**self.value,**change})
    def test_ids_keys_and_instants(self):
        for field,bad in (("source_id",self.value["source_id"]+"X"),("source_claim_id"," other "),
                          ("source_claim_id","\u200bhidden"),("source_claim_id","x"*257),
                          ("observed_at","2026-12-01T00:00:00+00:00"),("valid_from","2026-12-01"),
                          ("valid_to","2026-11-30T00:00:00Z"),
                          ("observed_at","2026-12-01X00:00:00Z"),("valid_from","20261201T000000Z"),
                          ("valid_from","2026-12-01T00:00:00.1234567Z")):
            with self.assertRaises(ValueError):
                manual_claim({**self.value,field:bad})
    def test_query_normalization_and_prohibited_history(self):
        value,token=query(uid(1),[])
        self.assertEqual((value.depth,value.limit,value.direction,token),(1,100,"both",None))
        other,_=query(uid(1),[("depth","02"),("limit","001"),("direction","incoming")])
        self.assertEqual((other.depth,other.limit,other.direction),(2,1,"incoming"))
        for pairs in ([("depth","1"),("depth","2")],[("valid_at","2026-12-01T00:00:00Z")],
                      [("known_at","2026-12-01T00:00:00Z")],[("tenant_id",uid(2))],
                      [("limit","201")],[("depth","3")],[("limit","-1")],[("limit","1.0")],
                      [("limit","١")],[("direction","out")]):
            with self.assertRaises(ValueError):
                query(uid(1),pairs)
    def test_cursor_selector_does_not_parse_unsigned_json(self):
        token=uid(4)+"~key.encoded.signature"
        self.assertEqual(split_cursor(token),(uid(4),"key.encoded.signature"))
        self.assertEqual(query(uid(1),[("cursor",token)])[1],token)
        for bad in ("",uid(4)+"~",uid(4)+"~~body","not-uuid~body",token+"\n",token+" ","x"*4097):
            with self.assertRaises(ValueError):
                split_cursor(bad)

if __name__=="__main__":
    unittest.main()
