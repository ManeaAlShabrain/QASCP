"""Pure request validation against the original connector intake profile."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from qascp.observation_commands import observation


class ObservationCommands(unittest.TestCase):
    def value(self):
        return {"schema_version":"1.0","connector_id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                "source_event_id":"one","observed_at":"2026-12-01T00:00:00Z","event_type":"login.failed",
                "resources":[{"kind":"identity","source_id":"external-user"}]}

    def test_all_fields_and_unresolved_references(self):
        value=self.value()
        value.update(corrects_source_event_id="prior",original_evidence_claim={"authorized_reference":"file:///unread",
                                                                             "claimed_sha256":"a"*64})
        self.assertEqual(observation(value),value)

    def test_uuid_normalization_preserves_other_source_values(self):
        value=self.value()
        value["connector_id"]=value["connector_id"].upper()
        value["source_event_id"]="Case\0\U0001f680"
        self.assertEqual(observation(value)["connector_id"],self.value()["connector_id"])
        self.assertEqual(observation(value)["source_event_id"],value["source_event_id"])

    def test_timestamps_retain_offset_and_precision(self):
        for stamp in ("2026-12-01t01:02:03z","2026-12-01T01:02:03.123456789+03:00"):
            value=self.value();value["observed_at"]=stamp
            self.assertEqual(observation(value)["observed_at"],stamp)
        for stamp in ("2026-12-01X00:00:00Z","2026-12-01T00:00:00+00:61","2026-02-30T00:00:00Z","2026-12-01T00:00:00"):
            value=self.value();value["observed_at"]=stamp
            with self.assertRaises(ValueError):
                observation(value)

    def test_missing_and_caller_authority_rejected(self):
        for field in self.value():
            value=self.value();del value[field]
            with self.assertRaises((ValueError,TypeError)):
                observation(value)
        for field in ("tenant_id","trusted_context","received_payload_digest","normalizer_version","original_evidence_status"):
            value=self.value();value[field]="forged"
            with self.assertRaises(ValueError):
                observation(value)

    def test_resource_identity_uniqueness_and_bounds(self):
        value=self.value();value["resources"]*=2
        with self.assertRaises(ValueError):
            observation(value)
        value=self.value();value["resources"]=[{"kind":"asset","source_id":str(i)} for i in range(100)]
        self.assertEqual(len(observation(value)["resources"]),100)
        value["resources"].append({"kind":"asset","source_id":"last"})
        with self.assertRaises(ValueError):
            observation(value)
        for kind in ("control",None,True):
            value=self.value();value["resources"][0]["kind"]=kind
            with self.assertRaises(ValueError):
                observation(value)

    def test_strings_and_claim_values(self):
        for field,bad in (("source_event_id",""),("source_event_id","x"*257),("source_event_id","\ud800"),
                          ("event_type","UpperCase"),("event_type","a"),("connector_id","not-a-uuid")):
            value=self.value();value[field]=bad
            with self.assertRaises((ValueError,UnicodeError)):
                observation(value)
        value=self.value();value["original_evidence_claim"]={"authorized_reference":"x","claimed_sha256":"F"*64}
        with self.assertRaises(ValueError):
            observation(value)
