# -*- coding: utf-8 -*-
"""M2-07 / M2-09：统一路由入口、错误码、策略切换与日志格式。"""

from __future__ import annotations

import unittest

import config
from ryu_app.graph import NetworkGraph
from ryu_app.route_service import (RouteError, RouteService,
                                   format_route_log)
from tests.graph_fixtures import path_is_valid, random_connected_graph


class TestRouteService(unittest.TestCase):
    def setUp(self):
        self.graph = random_connected_graph(71, n_switches=7, extra_edges=4)
        self.service = RouteService(self.graph)

    def test_three_strategies_return_valid_paths(self):
        for strategy in config.STRATEGIES:
            result = self.service.route("h1", "h4", demand_mbps=2.0,
                                        strategy=strategy)
            self.assertTrue(result["ok"], (strategy, result))
            self.assertEqual(result["strategy"], strategy)
            path_is_valid(self, self.graph, result["path"], "h1", "h4")
            self.assertGreaterEqual(result["compute_ms"], 0.0)
            self.assertIn("switch_path", result)
            self.assertEqual(result["hops"],
                             max(0, len(result["switch_path"]) - 1))

    def test_invalid_strategy_raises_400(self):
        with self.assertRaises(RouteError) as ctx:
            self.service.route("h1", "h4", strategy="bad")
        self.assertEqual(ctx.exception.code, "invalid_strategy")
        self.assertEqual(ctx.exception.status, 400)

    def test_unknown_node_raises_404(self):
        with self.assertRaises(RouteError) as ctx:
            self.service.route("h9", "h4")
        self.assertEqual(ctx.exception.code, "unknown_node")
        self.assertEqual(ctx.exception.status, 404)

    def test_no_path_returns_error_dict(self):
        graph = NetworkGraph()
        graph.add_node(1)
        graph.add_node(2)
        result = RouteService(graph).route(1, 2)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no_path")
        self.assertEqual(result["path"], [])

    def test_switch_only_affects_new_calls(self):
        first = self.service.route("h1", "h4", strategy="spf")
        old_path = list(first["path"])
        self.service.set_strategy("mst")
        second = self.service.route("h1", "h4")
        self.assertEqual(second["strategy"], "mst")
        self.assertEqual(first["path"], old_path)

    def test_spf_and_mst_paths_can_differ(self):
        graph = NetworkGraph()
        graph.add_link(1, 2, weight=1.0)
        graph.add_link(2, 3, weight=1.0)
        graph.add_link(1, 3, weight=1.5)   # 非树边，MST 必须绕行
        service = RouteService(graph)
        spf_result = service.route(1, 3, strategy="spf")
        mst_result = service.route(1, 3, strategy="mst")
        self.assertEqual(spf_result["switch_path"], ["s1", "s3"])
        self.assertEqual(mst_result["switch_path"], ["s1", "s2", "s3"])
        self.assertEqual(spf_result["hops"], 1)
        self.assertEqual(mst_result["hops"], 2)

    def test_metrics_recorded_per_strategy(self):
        for strategy in config.STRATEGIES:
            self.service.route("h1", "h4", strategy=strategy)
        stats = self.service.stats()
        self.assertEqual(stats["strategy"], "spf")
        self.assertEqual(stats["available_strategies"],
                         ["spf", "mst", "custom"])
        for strategy in config.STRATEGIES:
            self.assertEqual(stats["metrics"][strategy]["count"], 1)
            self.assertGreaterEqual(stats["metrics"][strategy]["p50_ms"], 0.0)

    def test_format_route_log(self):
        result = self.service.route("h1", "h4", demand_mbps=5.0,
                                    strategy="custom")
        line = format_route_log(result, 5.0)
        self.assertIn("[Traffic] Flow h1->h4 (5.0Mbps)", line)
        self.assertIn("routed via [CUSTOM] path:", line)
        self.assertIn("Time:", line)
        self.assertTrue(line.endswith("ms"))


if __name__ == "__main__":
    unittest.main()
