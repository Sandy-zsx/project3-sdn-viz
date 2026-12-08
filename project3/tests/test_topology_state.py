# -*- coding: utf-8 -*-
"""M1-02 / M1-03：拓扑事件、派生状态、假主机剔除与安全闸。"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from tests.fakes import (FakeDatapath, FakeReq, load_grid, make_app,
                         make_rest, resp_json)


class TestTopologyState(unittest.TestCase):
    def test_grid_graph(self):
        app = load_grid(make_app())
        self.assertEqual(len(app.graph), 16)
        self.assertEqual(len(app.link_pairs), 24)
        self.assertEqual(sum(len(nbrs) for nbrs in app.graph.values()) // 2, 24)
        self.assertEqual(app.half_links, set())
        self.assertEqual(app.switch_ids, sorted(range(1, 17)))

    def test_edge_is_bidirectional(self):
        app = load_grid(make_app())
        for a, nbrs in app.graph.items():
            for b in nbrs:
                self.assertIn(a, app.graph[b])

    def test_hosts_discovered(self):
        app = load_grid(make_app())
        self.assertEqual(len(app.host_loc), 4)
        self.assertEqual(app.host_loc["00:00:00:00:00:01"][0], 1)
        self.assertEqual(app.host_loc["00:00:00:00:00:02"][0], 4)
        self.assertEqual(app.host_loc["00:00:00:00:00:03"][0], 13)
        self.assertEqual(app.host_loc["00:00:00:00:00:04"][0], 16)

    def test_prune_bogus_host_on_switch_port(self):
        app = load_grid(make_app())
        bogus = "fe:00:00:00:00:99"
        app.hosts[bogus] = (1, 1)          # 端口 1 是交换机间链路端口
        app.host_loc[bogus] = (1, 1)
        app._recompute()
        self.assertNotIn(bogus, app.hosts)
        self.assertNotIn(bogus, app.host_loc)
        self.assertEqual(app._pruned_hosts, 1)

    def test_switch_features_installs_table_miss(self):
        app = make_app()
        datapath = FakeDatapath(1)
        app.switch_features_handler(
            SimpleNamespace(msg=SimpleNamespace(datapath=datapath)))
        self.assertEqual(len(datapath.msgs), 1)
        msg = datapath.msgs[0]
        self.assertEqual(msg.kind, "flow_mod")
        self.assertEqual(msg.priority, 0)
        self.assertEqual(msg.cookie, 0)

    def test_switch_leave_removes_node(self):
        app = load_grid(make_app())
        app.switch_leave_handler(
            SimpleNamespace(switch=SimpleNamespace(dp=SimpleNamespace(id=16))))
        self.assertNotIn(16, app.graph)
        self.assertNotIn(16, app.all_ports)


class TestSafetyGate(unittest.TestCase):
    def test_empty_topology_not_ready(self):
        app = make_app()
        ok, reason = app._topo_ready()
        self.assertFalse(ok)
        self.assertIn("尚未静默", reason)

    def test_full_grid_ready(self):
        app = load_grid(make_app())
        ok, reason = app._topo_ready()
        self.assertTrue(ok, reason)

    def test_half_link_blocks(self):
        app = load_grid(make_app())
        app.link_dir.pop((1, 2))
        app._recompute()
        self.assertIn(frozenset((1, 2)), app.half_links)
        ok, reason = app._topo_ready()
        self.assertFalse(ok)
        self.assertIn("单向", reason)

    def test_unknown_port_role_blocks(self):
        app = load_grid(make_app())
        del app.all_ports[16]
        ok, reason = app._topo_ready()
        self.assertFalse(ok)
        self.assertIn("端口没有发现完", reason)

    def test_route_api_returns_503_when_not_ready(self):
        app = make_app()
        ctl = make_rest(app)
        status, body = resp_json(ctl.post_route(
            FakeReq({"src": "h1", "dst": "h4"})))
        self.assertEqual(status, 503)
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"], "topology_not_ready")
        self.assertIn("message", body)


if __name__ == "__main__":
    unittest.main()
