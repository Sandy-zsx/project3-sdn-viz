# -*- coding: utf-8 -*-
"""M1-04 ~ M1-07：REST 形状、错误码、快照序列化与路由注册。"""

from __future__ import annotations

import json
import unittest

from ryu_app.project3_controller import Project3RestController
from tests.fakes import (FakeReq, load_grid, make_app, make_rest, resp_json)


class TestTopologyAPI(unittest.TestCase):
    def setUp(self):
        self.app = load_grid(make_app())
        self.ctl = make_rest(self.app)

    def test_unified_topology_shape(self):
        status, body = resp_json(self.ctl.get_api_topology(FakeReq()))
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(len(body["nodes"]), 16)
        self.assertEqual(len(body["hosts"]), 4)
        self.assertEqual(body["mst_edges"], [])

        switch_links = [l for l in body["links"] if l["type"] == "switch"]
        host_links = [l for l in body["links"] if l["type"] == "host"]
        self.assertEqual(len(switch_links), 24)
        self.assertEqual(len(host_links), 4)

        meta = body["meta"]
        self.assertEqual(meta["n_switches"], 16)
        self.assertEqual(meta["n_switch_links"], 24)
        self.assertEqual(meta["n_hosts"], 4)
        self.assertEqual(meta["n_host_links"], 4)
        self.assertEqual(meta["strategy"], "spf")
        self.assertEqual(meta["active_flows"], 0)
        self.assertIn("max_utilization", meta)
        self.assertIn("avg_utilization", meta)

    def test_all_id_name_port_are_strings(self):
        _status, body = resp_json(self.ctl.get_api_topology(FakeReq()))
        for node in body["nodes"]:
            self.assertIsInstance(node["id"], str)
            self.assertIsInstance(node["name"], str)
            for port in node["ports"]:
                self.assertIsInstance(port, str)
        for link in body["links"]:
            self.assertIsInstance(link["id"], str)
            self.assertIsInstance(link["src_port"], str)
            self.assertIsInstance(link["dst_port"], str)
        for host in body["hosts"]:
            self.assertIsInstance(host["id"], str)
            self.assertIsInstance(host["port"], str)
            self.assertIsInstance(host["switch"], str)

    def test_link_fields_for_frontend(self):
        _status, body = resp_json(self.ctl.get_api_topology(FakeReq()))
        link = body["links"][0]
        for key in ("id", "src", "dst", "capacity_mbps", "utilization",
                    "weight", "status"):
            self.assertIn(key, link)
        self.assertEqual(link["capacity_mbps"], 10)
        self.assertEqual(link["utilization"], 0.0)
        self.assertEqual(link["status"], "up")

    def test_compat_topology(self):
        status, body = resp_json(self.ctl.get_topology(FakeReq()))
        self.assertEqual(status, 200)
        self.assertEqual(len(body["switches"]), 16)
        self.assertEqual(len(body["links"]), 24)
        self.assertEqual(len(body["hosts"]), 4)
        self.assertEqual(body["summary"]["n_switches"], 16)
        self.assertEqual(body["summary"]["n_switch_links"], 24)
        self.assertEqual(body["summary"]["n_hosts"], 4)
        self.assertEqual(body["summary"]["n_host_links"], 4)
        self.assertEqual(body["spanning_tree"]["root"], 1)

        link = body["links"][0]
        self.assertIn("utilization", link)
        self.assertIn("weight", link)
        self.assertIn("capacity_mbps", link)
        self.assertEqual(link["utilization"], 0.0)

    def test_health_and_algo_status(self):
        status, health = resp_json(self.ctl.get_api_health(FakeReq()))
        self.assertEqual(status, 200)
        self.assertEqual(health["controller"], "project3")
        self.assertEqual(health["strategy"], "spf")
        self.assertIn("topology", health)
        self.assertIn("engine", health)
        self.assertTrue(health["topology"]["ready"])

        status, algo = resp_json(self.ctl.get_algo_status(FakeReq()))
        self.assertEqual(status, 200)
        self.assertEqual(algo["strategy"], "spf")
        self.assertEqual(algo["available_strategies"],
                         ["spf", "mst", "custom"])


class TestRouteErrors(unittest.TestCase):
    def setUp(self):
        self.app = load_grid(make_app())
        self.ctl = make_rest(self.app)

    def test_invalid_json_400(self):
        status, body = resp_json(self.ctl.post_route(FakeReq(raw=b"{not-json")))
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"], "invalid_json")
        self.assertIn("message", body)

    def test_missing_field_400(self):
        status, body = resp_json(self.ctl.post_route(FakeReq({"src": "h1"})))
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "missing_field")

    def test_unknown_host_404(self):
        status, body = resp_json(self.ctl.post_route(
            FakeReq({"src": "h9", "dst": "h4"})))
        self.assertEqual(status, 404)
        self.assertEqual(body["error"], "host_not_found")

    def test_duplicate_flow_409(self):
        self.app.active_flows["f00001"] = {"src": "h1", "dst": "h4"}
        status, body = resp_json(self.ctl.post_route(FakeReq(
            {"src": "h1", "dst": "h4", "flow_id": "f00001"})))
        self.assertEqual(status, 409)
        self.assertEqual(body["error"], "flow_exists")

    def test_ready_route_installs_flow(self):
        status, body = resp_json(self.ctl.post_route(
            FakeReq({"src": "h1", "dst": "h4"})))
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertGreaterEqual(body["flows_installed"], 1)


class TestSnapshotAndRegistration(unittest.TestCase):
    def test_snapshots_are_json_serializable(self):
        app = load_grid(make_app())
        api = app.snapshot_api()
        compat = app.snapshot_compat()
        json.dumps(api, ensure_ascii=False)
        json.dumps(compat, ensure_ascii=False)

    def test_routes_registered(self):
        expected = {
            Project3RestController.get_api_health: ("p3", "/api/health"),
            Project3RestController.get_api_topology: ("p3", "/api/topology"),
            Project3RestController.get_topology: ("p3", "/topology"),
            Project3RestController.get_algo_status: ("p3", "/api/algo/status"),
            Project3RestController.post_algo_switch: ("p3", "/api/algo/switch"),
            Project3RestController.post_route: ("p3", "/api/route"),
            Project3RestController.delete_route: ("p3", "/api/route/{flow_id}"),
        }
        for method, (group, path) in expected.items():
            info = method.routing_info
            self.assertEqual(info["name"], group)
            self.assertEqual(info["path"], path)


if __name__ == "__main__":
    unittest.main()
