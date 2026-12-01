"""Installed-wheel/core-contract tests; no graph HTTP/DB claim is made."""

from datetime import datetime, timedelta, timezone
import base64
import json
from pathlib import Path
import unittest
from uuid import uuid4

import jsonschema
import qascp.graph_core as core
from qascp.graph_cursor import CursorKeys
from qascp.graph_snapshots import Snapshots
from support import ROOT


class InstalledGraphCore(unittest.TestCase):
    def test_installed_core_complete_and_signed_truncated_pages_match_selected_contract(self):
        self.assertFalse(Path(core.__file__).resolve().is_relative_to(ROOT/"src"))
        now=datetime(2026,12,1,tzinfo=timezone.utc)
        ids=[str(uuid4()) for _ in range(8)]
        scope=core.Scope(ids[0],ids[1],"test-current-membership-and-policy")
        nodes=(core.Node(ids[4],"asset"),core.Node(ids[5],"identity"),core.Node(ids[6],"asset"))
        edges=(core.Edge(str(uuid4()),ids[4],ids[5],"runs_as",ids[7],0.5,now,now),
               core.Edge(str(uuid4()),ids[5],ids[6],"accesses",ids[7],0.5,now,now,"entitlement"))
        snapshot=core.Snapshot(scope,ids[2],ids[3],"synthetic-test-position",now,now,now+timedelta(seconds=300),nodes,edges)
        store=Snapshots(clock=lambda:now.timestamp(),monotonic=lambda:1000)
        store.add(snapshot,scope)
        snapshot=store.get(ids[2],scope)
        query=core.Query(ids[4],depth=2,limit=1)
        keys=CursorKeys(clock=lambda:now.timestamp())
        schema=json.loads((ROOT/"contracts/qascp-2/graph/neighborhood-page.schema.json").read_text())
        validator=jsonschema.Draft202012Validator(schema,format_checker=jsonschema.FormatChecker())
        args=(snapshot,query,scope,{n.id for n in nodes},{e.id for e in edges},{ids[7]},now)
        page,last=core.neighborhood(*args)
        self.assertTrue(page["truncated"])
        page["next_cursor"]=keys.issue(snapshot,query,scope,last)
        encoded=page["next_cursor"].split(".")[1]
        payload=json.loads(base64.urlsafe_b64decode(encoded+"="*(-len(encoded)%4)))
        binding=json.loads((ROOT/"contracts/qascp-2/graph/cursor-binding.schema.json").read_text())
        jsonschema.Draft202012Validator(binding,format_checker=jsonschema.FormatChecker()).validate(payload)
        validator.validate(page)
        position=keys.verify(page["next_cursor"],snapshot,query,scope)
        final,last=core.neighborhood(*args,after=position)
        self.assertIsNone(last)
        self.assertFalse(final["truncated"])
        validator.validate(final)
        self.assertEqual({e["id"] for p in (page,final) for e in p["edges"]},{e.id for e in edges})
        store.invalidate_resources(scope.tenant_id,{ids[7]})
        with self.assertRaises(core.GraphUnavailable):
            store.get(ids[2],scope)
