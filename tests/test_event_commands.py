"""Event commands cannot replace source facts or the selected resolution."""
import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('event_commands',Path(__file__).resolve().parents[1]/'src/qascp/event_commands.py')
commands=importlib.util.module_from_spec(spec);spec.loader.exec_module(commands)


class EventCommandTests(unittest.TestCase):
    def test_explicit_resolution(self):
        value={'schema_version':'0.1','resolution_id':'33333333-3333-4333-8333-333333333333'}
        self.assertEqual(commands.command(value),value)

    def test_no_fact_or_authority_fields(self):
        for field in ('tenant_id','event_id','event_type','bindings','observed_at','actor_id','projection_state'):
            with self.subTest(field=field),self.assertRaises(ValueError):
                commands.command({'schema_version':'0.1','resolution_id':'33333333-3333-4333-8333-333333333333',field:'forged'})

    def test_canonical_uuid_and_exact_profile(self):
        for value in (None,[],{}, {'schema_version':'1.0','resolution_id':'33333333-3333-4333-8333-333333333333'},
                      {'schema_version':'0.1','resolution_id':False},{'schema_version':'0.1','resolution_id':'33333333333343338333333333333333'},
                      {'schema_version':'0.1','resolution_id':'ABCDEFAB-3333-4333-8333-333333333333'}):
            with self.subTest(value=value),self.assertRaises((ValueError,TypeError)):
                commands.command(value)
