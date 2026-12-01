"""Logical manual command identity and bounded typed source references."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from qascp.resolution_commands import bindings,digest


class ResolutionCommands(unittest.TestCase):
    def item(self,kind="asset",source="external"):
        return {"kind":kind,"source_id":source,"resource_id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}
    def command(self,items):
        return {"schema_version":"0.1","bindings":items}
    def test_logical_order_does_not_change_digest(self):
        first,second=self.item(source="a"),self.item(source="b")
        self.assertEqual(digest(bindings(self.command([first,second]))),digest(bindings(self.command([second,first]))))
    def test_exact_unicode_and_nul_are_preserved(self):
        item=self.item(source="Case\0\U0001f680")
        self.assertEqual(bindings(self.command([item])),[item])
        self.assertNotEqual(digest([item]),digest([self.item(source="case\0\U0001f680")]))
    def test_duplicate_reference_is_not_a_second_binding(self):
        first=self.item();second={**first,"resource_id":"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"}
        with self.assertRaises(ValueError):
            bindings(self.command([first,second]))
    def test_boundary_count(self):
        items=[self.item(source=str(i)) for i in range(100)]
        self.assertEqual(len(bindings(self.command(items))),100)
        for values in ([],items+[self.item(source="overflow")]):
            with self.assertRaises(ValueError):
                bindings(self.command(values))
    def test_authority_fields_and_wrong_versions(self):
        for field in ("tenant_id","actor_id","verified","projection_state"):
            command=self.command([self.item()]);command[field]="forged"
            with self.assertRaises(ValueError):
                bindings(command)
        with self.assertRaises(ValueError):
            bindings({"schema_version":"1.0","bindings":[self.item()]})
    def test_bad_kinds_ids_and_source_scalars(self):
        for key,value in (("kind","finding"),("resource_id","bad"),("source_id",""),("source_id","x"*257),("source_id","\ud800")):
            item=self.item();item[key]=value
            with self.assertRaises((ValueError,UnicodeError)):
                bindings(self.command([item]))
