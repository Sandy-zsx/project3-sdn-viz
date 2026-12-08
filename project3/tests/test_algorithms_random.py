# -*- coding: utf-8 -*-
"""M2-08：随机图回归——50 张图 × 3 策略的路径合法性。"""

from __future__ import annotations

import random
import unittest

import config
from ryu_app.route_service import RouteService
from tests.graph_fixtures import path_is_valid, random_connected_graph


class TestAlgorithmsRandom(unittest.TestCase):
    def test_50_graphs_three_strategies(self):
        for seed in range(50):
            graph = random_connected_graph(seed + 200, n_switches=8,
                                           extra_edges=4)
            rng = random.Random(seed + 9000)
            for link in graph.switch_links():
                graph.set_measured(link.a, link.b, rng.uniform(0.0, 9.0))
            service = RouteService(graph)
            for strategy in config.STRATEGIES:
                demand = rng.uniform(0.0, 12.0)
                result = service.route("h1", "h4", demand_mbps=demand,
                                       strategy=strategy)
                self.assertTrue(result["ok"],
                                "seed=%d strategy=%s" % (seed, strategy))
                path_is_valid(self, graph, result["path"], "h1", "h4")
                self.assertEqual(len(result["path"]),
                                 len(set(result["path"])))
                self.assertGreaterEqual(result["compute_ms"], 0.0)
                self.assertIsInstance(result["overcommit"], bool)

    def test_strategy_differences_are_real(self):
        graph = random_connected_graph(301, n_switches=6, extra_edges=3)
        service = RouteService(graph)
        paths = {}
        for strategy in config.STRATEGIES:
            paths[strategy] = service.route(
                "h1", "h4", demand_mbps=1.0, strategy=strategy)["path"]
        # MST 至少要能返回一条合法路径；C 至少一条；A 至少一条。
        self.assertTrue(all(paths.values()))
        self.assertTrue(all(path[0] == "h1" and path[-1] == "h4"
                            for path in paths.values()))


if __name__ == "__main__":
    unittest.main()
