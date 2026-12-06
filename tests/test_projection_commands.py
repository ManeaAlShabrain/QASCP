"""No implicit confidence, source timestamp rounding or caller-controlled receipt."""
import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('projection_commands',Path(__file__).resolve().parents[1]/'src/qascp/projection_commands.py')
commands=importlib.util.module_from_spec(spec);spec.loader.exec_module(commands)


class ProjectionCommands(unittest.TestCase):
    def test_exact_profile(self):
        value={'tenant_id':'11111111-1111-4111-8111-111111111111','event_id':'22222222-2222-4222-8222-222222222222','confidence':1}
        self.assertEqual(commands.command(value)['confidence'],1.0)
        for x in (True,float('nan'),float('inf'),-0.1,1.1,'0.4',None):
            with self.subTest(confidence=x),self.assertRaises(ValueError): commands.command({**value,'confidence':x})

    def test_authority_and_receipt_not_caller_controlled(self):
        value={'tenant_id':'11111111-1111-4111-8111-111111111111','event_id':'22222222-2222-4222-8222-222222222222','confidence':0.4}
        for field in ('receipt_id','consumer_version','actor_id','outcome','generation_id'):
            with self.subTest(field=field),self.assertRaises(ValueError): commands.command({**value,field:'forged'})

    def test_source_instant_exact_supported_precision(self):
        self.assertEqual(commands.source_time('2026-12-06t03:04:05.123456+03:00').isoformat(),'2026-12-06T00:04:05.123456+00:00')
        for value in ('2026-12-06T00:00:00.1234567Z','2026-12-06','not-a-date',None):
            with self.subTest(value=value),self.assertRaises(ValueError): commands.source_time(value)
