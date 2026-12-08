# -*- coding: utf-8 -*-
"""M2-06：策略 C 的代价函数、绕开拥塞与饱和边降级。"""

from __future__ import annotations

import unittest

from ryu_app.algorithms.residual import (edge_cost, evaluate_path,
                                         residual_route)
from ryu_app.graph import NetworkGraph
from tests.graph_fixtures import path_is_valid, random_connected_graph


def diamond():
    graph = NetworkGraph(capacity_mbps=10)
    for u, v in ((1, 2), (2, 4), (1, 3), (3, 4)):
        graph.add_link(u, v)
    return graph


class TestResidualCost(unittest.TestCase):
    def test_hand_computed_cost(self):
        graph = NetworkGraph(capacity_mbps=10)
        graph.add_link(1, 2)
        graph.set_measured(1, 2, 5.0)
        link = graph.link(1, 2)
        # (5+2)/10 = 0.7 -> rho=0.3 -> 1/0.3 + 0.2
        self.assertAlmostEqual(edge_cost(link, 1, 2, demand_mbps=2),
                               1.0 / 0.3 + 0.2, places=9)

    def test_eps_floor_and_overcommit(self):
        graph = NetworkGraph(capacity_mbps=10)
        graph.add_link(1, 2)
        link = graph.link(1, 2)
        graph.set_measured(1, 2, 9.95)
        self.assertAlmostEqual(edge_cost(link, 1, 2), 1.0 / 0.01 + 0.2,
                               places=9)
        graph.set_measured(1, 2, 10.0)
        self.assertEqual(edge_cost(link, 1, 2), 100.0)
        graph.set_measured(1, 2, 12.0)
        self.assertEqual(edge_cost(link, 1, 2), 100.0)

    def test_evaluate_path_reports_overcommit(self):
        graph = NetworkGraph(capacity_mbps=10)
        graph.add_link(1, 2)
        graph.set_measured(1, 2, 9.0)
        max_util, overcommit, cost = evaluate_path(graph, [1, 2], 2.0)
        self.assertGreater(max_util, 1.0)
        self.assertTrue(overcommit)
        self.assertEqual(cost, 100.0)


class TestResidualRouting(unittest.TestCase):
    def test_idle_path_preferred(self):
        graph = diamond()
        graph.set_measured(1, 2, 8.0)
        graph.set_measured(2, 4, 8.0)
        result = residual_route(graph, 1, 4, demand_mbps=1.0)
        self.assertEqual(result.path, [1, 3, 4])
        self.assertFalse(result.overcommit)
        self.assertLess(result.max_utilization, 0.2)

    def test_80_percent_loaded_edge_avoided(self):
        graph = NetworkGraph(capacity_mbps=10)
        for u, v in ((1, 2), (2, 3), (1, 4), (4, 3)):
            graph.add_link(u, v)
        graph.set_measured(1, 2, 8.0)
        graph.set_measured(2, 3, 8.0)
        result = residual_route(graph, 1, 3, demand_mbps=1.0)
        self.assertEqual(result.path, [1, 4, 3])

    def test_saturated_edge_still_reachable(self):
        graph = NetworkGraph(capacity_mbps=10)
        graph.add_link(1, 2)
        graph.set_measured(1, 2, 10.0)
        result = residual_route(graph, 1, 2, demand_mbps=1.0)
        self.assertTrue(result.ok)
        self.assertEqual(result.path, [1, 2])
        self.assertTrue(result.overcommit)
        self.assertGreater(result.max_utilization, 1.0)

    def test_host_endpoints_and_path_legal(self):
        graph = random_connected_graph(61, n_switches=7, extra_edges=4)
        result = residual_route(graph, "h1", "h4", demand_mbps=3.0)
        path_is_valid(self, graph, result.path, "h1", "h4")
        self.assertGreaterEqual(result.compute_ms, 0.0)

    def test_no_path(self):
        graph = NetworkGraph()
        graph.add_node(1)
        graph.add_node(2)
        result = residual_route(graph, 1, 2)
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, "no_path")


if __name__ == "__main__":
    unittest.main()
