# -*- coding: utf-8 -*-
"""M10-01：sdn-viz 依赖的 REST 契约与场景回放数据。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest

import ryu_app.project3_controller as controller_mod
from tests.fakes import (FakeReq, load_grid, make_app, make_rest,
                         resp_json)


class TestFrontendContract(unittest.TestCase):
    def setUp(self):
        self.app = load_grid(make_app())
        self.ctl = make_rest(self.app)

    def test_topology_fields_and_units(self):
        status, body = resp_json(self.ctl.get_api_topology(FakeReq()))
        self.assertEqual(status, 200)
        self.assertEqual(body["meta"]["strategy"], "spf")
        self.assertIn("active_flows", body["meta"])
        self.assertIn("max_utilization", body["meta"])
        self.assertIn("avg_utilization", body["meta"])
        switch_links = [link for link in body["links"]
                        if link["type"] == "switch"]
        host_links = [link for link in body["links"]
                      if link["type"] == "host"]
        self.assertEqual(len(switch_links), 24)
        self.assertEqual(len(host_links), 4)
        for link in body["links"]:
            self.assertIsInstance(link["utilization"], (int, float))
            self.assertGreaterEqual(link["utilization"], 0.0)
            self.assertIsInstance(link["capacity_mbps"], (int, float))
            self.assertIn("rx_bps", link)
            self.assertIn("tx_bps", link)

    def test_metrics_aliases_and_limit(self):
        self.app.stats.record("spf", 0, ts=1763000000.0)
        self.app.stats.record("spf", 1, ts=1763000002.0)
        status, body = resp_json(self.ctl.get_metrics_history(
            FakeReq(query="limit=1")))
        self.assertEqual(status, 200)
        self.assertEqual(body["interval_s"], 2.0)
        sample = body["samples"][0]
        for key in ("time", "ts", "max_util", "avg_util",
                    "max_utilization", "avg_utilization",
                    "strategy", "active_flows"):
            self.assertIn(key, sample)
        status, current = resp_json(self.ctl.get_metrics_current(FakeReq()))
        self.assertEqual(status, 200)
        for key in ("max_util", "avg_util", "max_utilization",
                    "avg_utilization", "strategy", "active_flows",
                    "reserved_mbps_total"):
            self.assertIn(key, current)

    def test_algo_switch_contract(self):
        status, body = resp_json(self.ctl.post_algo_switch(
            FakeReq({"strategy": "custom"})))
        self.assertEqual(status, 200)
        self.assertEqual(body["previous"], "spf")
        self.assertEqual(body["strategy"], "custom")
        self.assertTrue(body["existing_flows_unchanged"])

    def test_error_body_shape(self):
        status, body = resp_json(self.ctl.post_route(
            FakeReq({"src": "h9", "dst": "h4"})))
        self.assertEqual(status, 404)
        for key in ("ok", "error", "message"):
            self.assertIn(key, body)
        self.assertFalse(body["ok"])


class TestScenarioContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_dir = controller_mod.SCENARIO_DIR
        controller_mod.SCENARIO_DIR = self.tmp.name
        self.app = load_grid(make_app())
        self.ctl = make_rest(self.app)

    def tearDown(self):
        controller_mod.SCENARIO_DIR = self.old_dir
        self.tmp.cleanup()

    def _write(self, scenario_id="heavy_4x4"):
        payload = {
            "ok": True,
            "id": scenario_id,
            "name": "重载 4×4",
            "topology": "grid",
            "profile": "small",
            "trace_hash": "abc",
            "duration_s": 60.0,
            "nodes": [{"id": "s1", "type": "switch"}],
            "links": [{"id": "s1-s2", "src": "s1", "dst": "s2",
                       "capacity_mbps": 10}],
            "strategies": {
                "spf": {
                    "summary": {"peak_max_util": 100.0},
                    "samples": [{"t": 0.0, "max_util": 10.0,
                                 "avg_util": 5.0, "active_flows": 1,
                                 "links": {"s1-s2": 10.0}}],
                },
            },
        }
        with open(os.path.join(self.tmp.name, scenario_id + ".json"),
                  "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        index = {"ok": True, "scenarios": [{
            "id": scenario_id, "name": "重载 4×4",
            "topology": "grid", "trace_hash": "abc",
            "strategies": ["spf"],
        }]}
        with open(os.path.join(self.tmp.name, "index.json"), "w",
                  encoding="utf-8") as handle:
            json.dump(index, handle)

    def test_list_and_detail(self):
        self._write()
        status, body = resp_json(self.ctl.get_experiment_scenarios(FakeReq()))
        self.assertEqual(status, 200)
        self.assertEqual(body["scenarios"][0]["id"], "heavy_4x4")
        status, detail = resp_json(self.ctl.get_experiment_scenario(
            FakeReq(), scenario_id="heavy_4x4"))
        self.assertEqual(status, 200)
        self.assertEqual(detail["id"], "heavy_4x4")
        sample = detail["strategies"]["spf"]["samples"][0]
        self.assertIn("links", sample)

    def test_missing_index_503(self):
        status, body = resp_json(self.ctl.get_experiment_scenarios(FakeReq()))
        self.assertEqual(status, 503)
        self.assertEqual(body["error"], "scenario_data_unavailable")

    def test_unknown_and_traversal_404(self):
        self._write()
        status, body = resp_json(self.ctl.get_experiment_scenario(
            FakeReq(), scenario_id="nope"))
        self.assertEqual(status, 404)
        self.assertEqual(body["error"], "scenario_not_found")
        status, body = resp_json(self.ctl.get_experiment_scenario(
            FakeReq(), scenario_id="../secret"))
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
