"""Original synthetic unit tests; these are NOT HTTP/DB authorization evidence."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import unittest

from src.qascp.graph_core import (Edge, GraphBudgetExceeded, GraphError, GraphUnavailable,
                                 Node, Query, Scope, Snapshot, neighborhood)
from src.qascp.graph_cursor import CursorKeys


def uid(i):
    return f"00000000-0000-4000-8000-{i:012x}"


NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
SCOPE = Scope(uid(1), uid(2), "membership1:policy1")


class GraphFixture:
    def setUp(self):
        self.nodes = (Node(uid(10), "asset"), Node(uid(11), "identity"), Node(uid(12), "asset"))
        self.edges = (self.edge(20, 10, 11, "runs_as"), self.edge(21, 11, 12, "accesses", "entitlement"),
                      self.edge(22, 11, 10, "owns"))
        self.snapshot = self.snapshot_for(self.nodes, self.edges)

    def edge(self, i, source, target, relation, qualifier=None, **kwargs):
        values = dict(id=uid(i), source_id=uid(source), target_id=uid(target), relation=relation,
                      observation_id=uid(i+100000), confidence=0.6, valid_from=NOW-timedelta(seconds=10),
                      recorded_at=NOW, qualifier=qualifier)
        values.update(kwargs)
        return Edge(**values)

    def snapshot_for(self, nodes, edges):
        return Snapshot(SCOPE, uid(3), uid(4), "commit-1", NOW, NOW, NOW+timedelta(seconds=300), tuple(nodes), tuple(edges))

    def page(self, query=None, snapshot=None, **kwargs):
        snapshot = snapshot or self.snapshot
        values = dict(current_scope=SCOPE, visible_nodes={n.id for n in snapshot.nodes},
                      visible_edges={e.id for e in snapshot.edges}, visible_observations={e.observation_id for e in snapshot.edges}, now=NOW)
        values.update(kwargs)
        return neighborhood(snapshot, query or Query(uid(10), depth=2), **values)


class EventGraphTests(GraphFixture,unittest.TestCase):
    def test_event_association_and_hidden_event_cannot_bridge_visible_assets(self):
        nodes=(Node(uid(10),'asset'),Node(uid(11),'event'),Node(uid(12),'asset'))
        edges=(self.edge(20,11,10,'observed_on'),self.edge(21,11,12,'observed_on'))
        snapshot=self.snapshot_for(nodes,edges)
        page,_=self.page(snapshot=snapshot,visible_nodes={uid(10),uid(12)})
        self.assertEqual(page['edges'],[])
        self.assertEqual(page['nodes'],[{'id':uid(10),'kind':'asset'}])

    def test_observed_on_requires_event_to_asset_and_roundtrips_snapshot(self):
        from src.qascp.graph_snapshot_codec import encode,decode
        nodes=(Node(uid(10),'asset'),Node(uid(11),'event'))
        snapshot=self.snapshot_for(nodes,(self.edge(20,11,10,'observed_on'),))
        self.assertEqual(decode(encode(snapshot)),snapshot)
        with self.assertRaises(GraphError): self.snapshot_for(nodes,(self.edge(20,10,11,'observed_on'),))


class GraphCoreTests(GraphFixture, unittest.TestCase):
    def test_01_bfs_cycles_and_minimum_hop_order(self):
        page, after = self.page()
        self.assertEqual([e["id"] for e in page["edges"]], [uid(20), uid(22), uid(21)])
        self.assertEqual({n["id"] for n in page["nodes"]}, {n.id for n in self.nodes})
        self.assertIsNone(after)
        self.assertFalse(page["truncated"])
        self.assertEqual(page["snapshot"]["projection_state"], "unknown")

    def test_02_hidden_intermediate_cannot_bridge_visible_endpoints(self):
        page, _ = self.page(visible_nodes={uid(10), uid(12)})
        self.assertEqual(page["edges"], [])
        self.assertEqual(page["nodes"], [{"id": uid(10), "kind": "asset"}])

    def test_03_hidden_edge_and_provenance_filtered_before_expansion(self):
        for visibility in ({"visible_edges": {uid(21)}},
                           {"visible_observations": {self.edges[1].observation_id}}):
            page, _ = self.page(**visibility)
            self.assertEqual(page["edges"], [])
            self.assertEqual(len(page["nodes"]), 1)

    def test_04_missing_and_invisible_root_same_failure(self):
        messages = []
        for query, visible in ((Query(uid(99)), {uid(10)}), (Query(uid(10)), {uid(12)})):
            with self.assertRaises(GraphUnavailable) as caught:
                self.page(query, visible_nodes=visible)
            messages.append(str(caught.exception))
        self.assertEqual(messages[0], messages[1])

    def test_05_direction_and_depth_do_not_create_inverse_facts(self):
        out, _ = self.page(Query(uid(10), depth=1, direction="outgoing"))
        inc, _ = self.page(Query(uid(10), depth=1, direction="incoming"))
        self.assertEqual([e["relation"] for e in out["edges"]], ["runs_as"])
        self.assertEqual([e["relation"] for e in inc["edges"]], ["owns"])
        self.assertEqual(inc["edges"][0]["source_id"], uid(11))

    def test_06_half_open_intervals_future_claims_and_p5_denial(self):
        for edge in (replace(self.edges[0], valid_from=NOW+timedelta(seconds=1)),
                     replace(self.edges[0], valid_to=NOW)):
            page, _ = self.page(snapshot=self.snapshot_for(self.nodes, (edge,)))
            self.assertEqual(page["edges"], [])
        with self.assertRaises(GraphError):
            replace(self.snapshot, valid_at=NOW-timedelta(seconds=1))
        with self.assertRaises(GraphError):
            self.snapshot_for(self.nodes, (replace(self.edges[0], recorded_at=NOW+timedelta(seconds=1)),))

    def test_07_no_name_merge_confidence_aggregation_or_entitlement_inference(self):
        other = replace(self.edges[1], id=uid(23), observation_id=uid(123), qualifier="observed_use", confidence=0.2)
        page, _ = self.page(snapshot=self.snapshot_for(self.nodes, self.edges+(other,)))
        claims = [e for e in page["edges"] if e["relation"] == "accesses"]
        self.assertEqual([(e["qualifier"], e["confidence"]) for e in claims], [("entitlement",0.6),("observed_use",0.2)])
        self.assertEqual(len(page["nodes"]), 3)

    def test_08_keyset_pages_exact_complete_no_duplicate_edges(self):
        query = Query(uid(10), depth=2, limit=1)
        after, ids = None, []
        for _ in range(4):
            page, after = self.page(query, after=after)
            ids.extend(e["id"] for e in page["edges"])
            self.assertEqual(page["truncated"], after is not None)
            if after is None:
                break
        self.assertEqual(ids, [uid(20),uid(22),uid(21)])
        with self.assertRaises(GraphUnavailable):
            self.page(query, after=(1,uid(999)))

    def test_09_independent_node_budget_with_disjoint_second_hop_edges(self):
        root = Node(uid(100), "asset")
        identities = [Node(uid(200+i),"identity") for i in range(200)]
        assets = [Node(uid(500+i),"asset") for i in range(200)]
        edges = [self.edge(1000+i,100,200+i,"runs_as") for i in range(200)]
        edges += [self.edge(2000+i,200+i,500+i,"accesses","observed_use") for i in range(200)]
        snapshot = self.snapshot_for([root]+identities+assets,edges)
        after, counts, seen = None, [], []
        for _ in range(5):
            page, after = self.page(Query(root.id,depth=2,limit=200),snapshot,after=after)
            counts.append(len(page["edges"]))
            ids = {n["id"] for n in page["nodes"]}
            self.assertLessEqual(len(ids),201)
            self.assertIn(root.id,ids)
            self.assertTrue(all({e["source_id"],e["target_id"]}<=ids for e in page["edges"]))
            seen.extend(e["id"] for e in page["edges"])
            if after is None:
                break
        self.assertEqual(counts,[200,100,100])
        self.assertEqual(len(seen),len(set(seen)))
        self.assertEqual(set(seen),{e.id for e in edges})

    def test_10_invalid_typed_inputs_and_duplicate_ownership_rejected(self):
        for node in (lambda: Node(uid(10),"finding"),lambda: Node("NOT-UUID","asset")):
            with self.assertRaises(ValueError):
                node()
        for change in ({"confidence":float("nan")},{"confidence":True},{"confidence":1.1},
                       {"qualifier":"entitlement"},{"relation":"affects"},
                       {"valid_to":NOW-timedelta(seconds=10)},{"valid_from":NOW.replace(tzinfo=None)}):
            with self.assertRaises(GraphError):
                replace(self.edges[0],**change)
        for nodes,edges in ((self.nodes+self.nodes[:1],self.edges),(self.nodes,self.edges+self.edges[:1]),
                            (self.nodes,(replace(self.edges[0],target_id=uid(999)),)),
                            (self.nodes,(replace(self.edges[0],source_id=uid(11),target_id=uid(10)),))):
            with self.assertRaises(GraphError):
                self.snapshot_for(nodes,edges)

    def test_11_bounds_expiry_and_authority_fail_closed(self):
        with self.assertRaises(GraphError):
            replace(SCOPE,authorization_version=" ")
        for change in ({"depth":True},{"depth":3},{"limit":201},{"limit":0},{"direction":"all"}):
            with self.assertRaises(GraphError):
                Query(uid(10),**change)
        for scope in (replace(SCOPE,tenant_id=uid(6)),replace(SCOPE,principal_id=uid(7)),replace(SCOPE,authorization_version="revoked")):
            with self.assertRaises(GraphUnavailable):
                self.page(current_scope=scope)
        for now in (NOW-timedelta(microseconds=1),self.snapshot.expires_at):
            with self.assertRaises(GraphUnavailable):
                self.page(now=now)
        with self.assertRaises(GraphBudgetExceeded):
            replace(self.snapshot,edges=(self.edges[0],)*50001)
        with self.assertRaises(GraphBudgetExceeded):
            self.page(visible_nodes={uid(i) for i in range(10002)})

    def test_12_snapshot_is_immutable_and_input_order_does_not_change_page(self):
        with self.assertRaises(AttributeError):
            self.snapshot.nodes += (Node(uid(999),"asset"),)
        with self.assertRaises(GraphError):
            replace(self.snapshot,nodes=list(self.nodes))
        self.assertEqual(self.page(),self.page(snapshot=self.snapshot_for(tuple(reversed(self.nodes)),tuple(reversed(self.edges)))))

    def test_19_compute_budget_raises_instead_of_partial_complete_result(self):
        edges=tuple(replace(self.edges[0],id=uid(200000+i)) for i in range(10001))
        snapshot=self.snapshot_for(self.nodes,edges)
        with self.assertRaises(GraphBudgetExceeded):
            self.page(snapshot=snapshot)


class CursorTests(GraphFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.clock = NOW.timestamp()
        self.keys = CursorKeys(clock=lambda:self.clock)
        self.query = Query(uid(10),depth=2,limit=1)

    def issue(self):
        page,last = self.page(self.query)
        return self.keys.issue(self.snapshot,self.query,SCOPE,last)

    def test_13_roundtrip_cursor_continuation(self):
        token = self.issue()
        last = self.keys.verify(token,self.snapshot,self.query,SCOPE)
        page,_ = self.page(self.query,after=last)
        self.assertEqual(page["edges"][0]["id"],uid(22))

    def test_14_altered_signature_payload_key_and_oversize_rejected(self):
        token = self.issue()
        key,payload,signature = token.split(".")
        for bad in (token+"x",key+"."+payload+"A."+signature,"0"*32+"."+payload+"."+signature,
                    "synthetic-unsigned", "x"*4097,token.replace(".","..",1)):
            with self.assertRaises(GraphUnavailable):
                self.keys.verify(bad,self.snapshot,self.query,SCOPE)

    def test_15_exact_tenant_actor_query_snapshot_generation_commit_binding(self):
        token = self.issue()
        bindings = [(self.snapshot,replace(self.query,depth=1),SCOPE),(self.snapshot,replace(self.query,limit=2),SCOPE),
                    (self.snapshot,replace(self.query,direction="outgoing"),SCOPE),
                    (self.snapshot,replace(self.query,root_id=uid(12)),SCOPE)]
        bindings += [(replace(self.snapshot,**{k:v}),self.query,SCOPE) for k,v in
                     (("snapshot_id",uid(30)),("generation_id",uid(31)),("commit_position","commit2"))]
        bindings += [(replace(self.snapshot,scope=s),self.query,s) for s in
                     (replace(SCOPE,tenant_id=uid(40)),replace(SCOPE,principal_id=uid(41)),replace(SCOPE,authorization_version="new-policy"))]
        for snapshot,query,scope in bindings:
            with self.assertRaises(GraphUnavailable):
                self.keys.verify(token,snapshot,query,scope)

    def test_16_expiry_future_clock_restart_and_revocation(self):
        token = self.issue()
        for clock in (NOW.timestamp()-1,NOW.timestamp()+300):
            self.clock=clock
            with self.assertRaises(GraphUnavailable):
                self.keys.verify(token,self.snapshot,self.query,SCOPE)
        self.clock=NOW.timestamp()
        with self.assertRaises(GraphUnavailable):
            CursorKeys(clock=lambda:self.clock).verify(token,self.snapshot,self.query,SCOPE)
        self.keys.revoke_all()
        with self.assertRaises(GraphUnavailable):
            self.keys.verify(token,self.snapshot,self.query,SCOPE)

    def test_17_rotation_grace_and_bounded_key_storage(self):
        token=self.issue()
        self.clock+=1
        self.keys.rotate()
        self.assertEqual(self.keys.verify(token,self.snapshot,self.query,SCOPE),(1,uid(20)))
        self.keys.rotate()
        with self.assertRaises(GraphUnavailable):
            self.keys.verify(token,self.snapshot,self.query,SCOPE)
        self.assertLessEqual(len(self.keys._keys),2)

    def test_18_daily_automatic_rotation_and_old_key_cannot_issue(self):
        old=self.issue()
        old_key=old.split('.')[0]
        self.clock+=86400
        now=datetime.fromtimestamp(self.clock,timezone.utc)
        snapshot=replace(self.snapshot,knowledge_cutoff=now,valid_at=now,expires_at=now+timedelta(seconds=300),snapshot_id=uid(50))
        token=self.keys.issue(snapshot,self.query,SCOPE,(1,uid(20)))
        self.assertNotEqual(old_key,token.split('.')[0])
        self.assertEqual(self.keys.verify(token,snapshot,self.query,SCOPE),(1,uid(20)))
        self.clock+=300
        with self.assertRaises(GraphUnavailable):
            self.keys.verify(old,snapshot,self.query,SCOPE)
        for _ in range(10):
            self.keys.rotate()
        self.assertLessEqual(len(self.keys._keys),2)


if __name__ == "__main__":
    unittest.main()
