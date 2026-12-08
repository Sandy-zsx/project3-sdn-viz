# -*- coding: utf-8 -*-
"""M2-02 ~ M2-05：SPF、Kruskal、Prim、树路径与 MST 缓存。"""

from __future__ import annotations

import random
import unittest

from ryu_app.algorithms.mst import (MSTCache, kruskal, mst_route,
                                    path_in_adjacency, prim)
from ryu_app.algorithms.spf import spf_route
from ryu_app.graph import NetworkGraph
from tests.graph_fixtures import (brute_mst_weight, brute_shortest_cost,
                                  independent_bfs_tree_path, path_cost,
                                  path_is_valid,
                                  random_connected_graph)


class TestSPF(unittest.TestCase):
    def test_matches_bruteforce_100_graphs(self):
        for seed in range(100):
            graph = random_connected_graph(seed, n_switches=6, extra_edges=3)
            rng = random.Random(seed + 1000)
            src, dst = rng.sample(list(graph.switch_nodes()), 2)
            result = spf_route(graph, src, dst)
            path_is_valid(self, graph, result.path, src, dst)
            expected = brute_shortest_cost(graph, src, dst)
            self.assertAlmostEqual(result.cost, expected, places=9,
                                   msg="seed=%d src=%r dst=%r path=%r"
                                   % (seed, src, dst, result.path))

    def test_deterministic(self):
        graph = random_connected_graph(7, n_switches=8, extra_edges=5)
        first = spf_route(graph, 1, 8)
        second = spf_route(graph, 1, 8)
        self.assertEqual(first.path, second.path)
        self.assertAlmostEqual(first.cost, second.cost)

    def test_no_path(self):
        graph = NetworkGraph()
        graph.add_node(1)
        graph.add_node(2)
        result = spf_route(graph, 1, 2)
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, "no_path")


class TestMST(unittest.TestCase):
    def test_kruskal_properties_and_prim_equivalence_100(self):
        for seed in range(100):
            graph = random_connected_graph(seed, n_switches=8, extra_edges=4)
            n = len(graph.switch_nodes())
            k = kruskal(graph)
            p = prim(graph)
            self.assertEqual(len(k.edges), n - 1, "seed=%d" % seed)
            self.assertEqual(len(p.edges), n - 1, "seed=%d" % seed)
            self.assertTrue(k.connected)
            self.assertTrue(p.connected)
            self.assertAlmostEqual(k.total_weight, p.total_weight, places=9,
                                   msg="seed=%d" % seed)

    def test_matches_bruteforce_20_small_graphs(self):
        for seed in range(20):
            graph = random_connected_graph(seed, n_switches=5, extra_edges=2)
            k = kruskal(graph)
            p = prim(graph)
            expected = brute_mst_weight(graph)
            self.assertAlmostEqual(k.total_weight, expected, places=9,
                                   msg="seed=%d" % seed)
            self.assertAlmostEqual(p.total_weight, expected, places=9,
                                   msg="seed=%d" % seed)

    def test_mst_acyclic_connected(self):
        graph = random_connected_graph(11, n_switches=7, extra_edges=4)
        mst = kruskal(graph)
        adj = mst.adjacency()
        seen = set()
        stack = [min(mst.nodes)]
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            stack.extend(adj[node])
        self.assertEqual(seen, mst.nodes)
        self.assertEqual(len(mst.edges), len(mst.nodes) - 1)

    def test_tree_path_unique_and_matches_independent_bfs(self):
        graph = random_connected_graph(21, n_switches=8, extra_edges=5)
        mst = kruskal(graph)
        adj = mst.tree_adjacency(graph)
        path = path_in_adjacency(adj, "h1", "h4")
        expected = independent_bfs_tree_path(adj, "h1", "h4")
        self.assertEqual(path, expected)
        path_is_valid(self, graph, path, "h1", "h4")

    def test_host_path_on_same_switch(self):
        graph = NetworkGraph()
        graph.add_link(1, 2)
        graph.add_link("h1", 1, kind="host")
        graph.add_link("h2", 1, kind="host")
        mst = kruskal(graph)
        path = path_in_adjacency(mst.tree_adjacency(graph), "h1", "h2")
        self.assertEqual(path, ["h1", 1, "h2"])
        self.assertEqual(len([n for n in path if isinstance(n, int)]), 1)

    def test_cache_hit_and_invalidate(self):
        graph = random_connected_graph(31, n_switches=6, extra_edges=3)
        cache = MSTCache(graph)
        first = cache.route("h1", "h4")
        second = cache.route("h1", "h4")
        self.assertEqual(first.path, second.path)
        self.assertEqual(cache.recompute_count, 1)

        graph.set_measured(1, 2, 4.0)       # 负载变化不触发 MST 重算
        cache.route("h1", "h4")
        self.assertEqual(cache.recompute_count, 1)

        pair = next((a, b) for a in graph.switch_nodes()
                    for b in graph.switch_nodes()
                    if a < b and not graph.has_link(a, b))
        graph.add_link(*pair)               # 结构变化触发重算
        cache.route("h1", "h4")
        self.assertEqual(cache.recompute_count, 2)

    def test_mst_route_convenience(self):
        graph = random_connected_graph(41, n_switches=5, extra_edges=2)
        result = mst_route(graph, "h1", "h4")
        path_is_valid(self, graph, result.path, "h1", "h4")
        self.assertFalse(result.overcommit)
        self.assertGreaterEqual(result.compute_ms, 0.0)

    def test_mst_cost_matches_path_weight(self):
        graph = random_connected_graph(51, n_switches=6, extra_edges=3)
        result = mst_route(graph, 1, 6)
        self.assertAlmostEqual(result.cost, path_cost(graph, result.path),
                               places=9)


if __name__ == "__main__":
    unittest.main()
