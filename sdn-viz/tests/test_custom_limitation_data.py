#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T35 修订：校验 CUSTOM 贪心陷阱的 P3 算法推演数据。"""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from topology_spec import topology_signature  # noqa: E402

DATA = os.path.join(ROOT, "static", "data", "p3_showcase")
ANALYSIS = os.path.join(DATA, "limitation", "custom_greedy_trap.json")
SPEC = os.path.join(ROOT, "topology_specs", "demo_custom_trap.json")


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


class CustomLimitationDataTest(unittest.TestCase):
    def setUp(self):
        self.data = load(ANALYSIS)
        self.spec = load(SPEC)

    def test_metadata_and_signature(self):
        data = self.data
        self.assertEqual(data["kind"], "flow_analysis")
        self.assertEqual(data["source"], "p3_algorithm_simulation")
        self.assertIn("非实测", data["notice"])
        self.assertEqual(data["topology_id"], "demo_custom_trap")
        self.assertEqual(data["topology_signature"],
                         topology_signature(self.spec))
        self.assertEqual(data["strategy_order"], ["spf", "mst", "custom"])
        self.assertEqual(data["default_strategy"], "custom")
        self.assertEqual(data["samples"],
                         data["strategies"]["custom"]["steps"])

    def test_initial_then_three_flows(self):
        for strategy in ("spf", "mst", "custom"):
            steps = self.data["strategies"][strategy]["steps"]
            self.assertEqual(len(steps), 4, strategy)
            self.assertEqual(steps[0]["active_flows"], 0)
            self.assertEqual(steps[0]["path"], [])
            self.assertEqual(set(steps[0]["links"].values()), {0.0})
            self.assertEqual([s["flow_id"] for s in steps[1:]],
                             ["F0", "F1", "F2"], strategy)
            self.assertEqual([s["active_flows"] for s in steps[1:]],
                             [1, 2, 3], strategy)

    def test_custom_detours_and_overcommits(self):
        custom = self.data["strategies"]["custom"]
        steps = custom["steps"]
        self.assertEqual(steps[2]["switch_path"],
                         ["s1", "s3", "s4", "s5", "s6"])
        self.assertEqual(steps[2]["switch_hops"], 4)
        self.assertEqual(steps[3]["switch_path"], ["s4", "s5"])
        self.assertEqual(steps[3]["links"]["s4|s5"], 110.0)
        self.assertTrue(steps[3]["overcommit"])
        self.assertEqual(steps[3]["overcommit_flows"], 1)
        self.assertEqual(custom["summary"]["peak_max_util"], 110.0)
        self.assertEqual(custom["summary"]["overcommit_flows"], 1)
        self.assertEqual(custom["summary"]["bottleneck"]["a"], "s4")
        self.assertEqual(custom["summary"]["bottleneck"]["b"], "s5")

    def test_spf_and_mst_stay_safe(self):
        for strategy in ("spf", "mst"):
            data = self.data["strategies"][strategy]
            steps = data["steps"]
            self.assertEqual(steps[2]["switch_path"],
                             ["s1", "s2", "s6"])
            self.assertEqual(steps[3]["links"]["s4|s5"], 60.0)
            self.assertEqual(data["summary"]["peak_max_util"], 90.0)
            self.assertEqual(data["summary"]["overcommit_flows"], 0)
        mst_tree = ["-".join(edge)
                    for edge in self.data["strategies"]["mst"]["summary"]["tree_edges"]]
        self.assertNotIn("s5-s6", mst_tree)

    def test_link_snapshots_cover_every_physical_link(self):
        expected = {"|".join(sorted([l["a"], l["b"]]))
                    for l in self.spec["links"]}
        for strategy in ("spf", "mst", "custom"):
            for step in self.data["strategies"][strategy]["steps"]:
                self.assertEqual(set(step["links"]), expected, strategy)
                for key, value in step["links"].items():
                    a, b = key.split("|")
                    self.assertLessEqual(a, b)
                    self.assertGreaterEqual(value, 0.0)

    def test_knowledge_card_contains_the_evidence(self):
        knowledge = self.data["knowledge"]
        self.assertIn("局限", knowledge["title"])
        text = json.dumps(knowledge, ensure_ascii=False)
        self.assertIn("110", text)
        self.assertIn("90", text)
        self.assertIn("逐流", text)
        rows = {row["strategy"]: row for row in knowledge["comparison"]}
        self.assertEqual(rows["custom"]["peak_max_util"], 110.0)
        self.assertEqual(rows["custom"]["overcommit_flows"], 1)
        self.assertEqual(rows["spf"]["peak_max_util"], 90.0)
        self.assertEqual(rows["mst"]["overcommit_flows"], 0)


if __name__ == "__main__":
    unittest.main()
