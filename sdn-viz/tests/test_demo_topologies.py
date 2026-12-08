#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T33：校验收录进仓库的异构链路演示拓扑。"""
import collections
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from topology_spec import normalize_spec  # noqa: E402

DEMOS = ("demo_weighted_ring", "demo_weighted_mesh", "demo_weighted_ladder")


class DemoTopologyTest(unittest.TestCase):
    def load(self, name):
        path = os.path.join(ROOT, "topology_specs", name + ".json")
        with open(path, encoding="utf-8") as fh:
            return normalize_spec(json.load(fh))

    def test_valid_connected_and_heterogeneous(self):
        for name in DEMOS:
            spec = self.load(name)
            self.assertGreaterEqual(len(spec["switches"]), 4, name)
            self.assertGreaterEqual(len(spec["hosts"]), 2, name)
            names = {n["name"] for n in spec["switches"] + spec["hosts"]}
            adj = collections.defaultdict(list)
            for link in spec["links"]:
                adj[link["a"]].append(link["b"])
                adj[link["b"]].append(link["a"])
            seen = {spec["hosts"][0]["name"]}
            queue = list(seen)
            while queue:
                cur = queue.pop()
                for nxt in adj[cur]:
                    if nxt not in seen:
                        seen.add(nxt)
                        queue.append(nxt)
            self.assertEqual(seen, names, name)
            host_names = {h["name"] for h in spec["hosts"]}
            for host in host_names:
                self.assertEqual(len(adj[host]), 1, (name, host))
            costs = {
                round(link["delay_ms"] + 100 * link["loss"] +
                      10 / link["bw"], 6)
                for link in spec["links"]
            }
            self.assertGreater(len(costs), 1, name)

    def test_h1_h4_available_for_demo(self):
        for name in DEMOS:
            spec = self.load(name)
            hosts = {h["name"] for h in spec["hosts"]}
            self.assertIn("h1", hosts, name)
            self.assertIn("h4", hosts, name)


class CustomTrapTopologyTest(unittest.TestCase):
    def test_shape_and_all_links_ten_mbps(self):
        path = os.path.join(ROOT, "topology_specs", "demo_custom_trap.json")
        with open(path, encoding="utf-8") as fh:
            spec = normalize_spec(json.load(fh))
        self.assertEqual(len(spec["switches"]), 6)
        self.assertEqual(len(spec["hosts"]), 4)
        self.assertEqual(len(spec["links"]), 10)
        self.assertEqual({h["name"] for h in spec["hosts"]},
                         {"h1", "h2", "h3", "h4"})
        self.assertTrue(all(abs(l["bw"] - 10.0) < 1e-9
                            for l in spec["links"]))
        adj = collections.defaultdict(list)
        for link in spec["links"]:
            adj[link["a"]].append(link["b"])
            adj[link["b"]].append(link["a"])
        for host in ("h1", "h2", "h3", "h4"):
            self.assertEqual(len(adj[host]), 1, host)
        names = {n["name"] for n in spec["switches"] + spec["hosts"]}
        seen = {"h1"}
        queue = ["h1"]
        while queue:
            cur = queue.pop()
            for nxt in adj[cur]:
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        self.assertEqual(seen, names)


if __name__ == "__main__":
    unittest.main()
