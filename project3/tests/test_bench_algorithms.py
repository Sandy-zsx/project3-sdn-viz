# -*- coding: utf-8 -*-
"""M8：压测用例构造、图构建、worker 单用例。"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from benchmarks import bench_algorithms as bench


class TestBenchCase(unittest.TestCase):
    def test_grid_and_random_plans(self):
        grid = bench.make_case_plan("grid", 16, "sparse", 20261114)
        self.assertEqual(grid["n_switches"], 16)
        dense = bench.make_case_plan("grid", 16, "dense", 20261114)
        self.assertGreater(len(dense["edges"]), len(grid["edges"]))
        random_plan = bench.make_case_plan("random", 50, "dense", 20261114)
        self.assertEqual(random_plan["n_switches"], 50)

    def test_graph_build_includes_hosts_and_load(self):
        plan = bench.make_case_plan("grid", 16, "sparse", 20261114)
        graph = bench.build_network_graph(plan, "small", 0.3)
        self.assertEqual(len(graph.switch_nodes()), 16)
        for host in ("h1", "h2", "h3", "h4"):
            self.assertTrue(graph.has_node(host))
        link = graph.link(1, 2)
        self.assertGreaterEqual(link.measured_mbps(1, 2), 0.0)
        self.assertLessEqual(link.measured_mbps(1, 2), 3.0)

    def test_worker_returns_metrics(self):
        args = SimpleNamespace(
            kind="grid", size=16, density="sparse", strategy="custom",
            seed=20261114, profile="small", repeats=3, load_ratio=0.3)
        result = bench.worker(args)
        self.assertEqual(result["error"], "")
        self.assertTrue(result["warm_ok"])
        self.assertEqual(result["failures"], 0)
        self.assertGreater(result["p95_ms"], 0.0)
        self.assertGreater(result["rss_kb"], 0)


if __name__ == "__main__":
    unittest.main()
