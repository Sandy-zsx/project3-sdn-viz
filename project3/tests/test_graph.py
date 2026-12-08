# -*- coding: utf-8 -*-
"""M2-01：图模型、方向负载、主机接入与拓扑快照建图。"""

from __future__ import annotations

import unittest

from ryu_app.graph import (Link, NetworkGraph, display_node, node_sort_key,
                           normalize_node)
from tests.graph_fixtures import random_connected_graph


class TestGraphModel(unittest.TestCase):
    def test_link_symmetric_same_object(self):
        graph = NetworkGraph()
        link = graph.add_link(1, 2, capacity_mbps=10)
        self.assertIs(graph.link(1, 2), link)
        self.assertIs(graph.link(2, 1), link)
        self.assertEqual(graph.link("s1", "s2"), link)
        self.assertTrue(link.contains(2, 1))
        self.assertEqual(link.other(1), 2)

    def test_directional_loads_and_effective(self):
        graph = NetworkGraph()
        graph.add_link(1, 2)
        graph.set_measured(1, 2, 3.0)
        graph.set_reserved(1, 2, 5.0)
        graph.set_measured(2, 1, 1.0)
        self.assertEqual(graph.effective_mbps(1, 2), 5.0)
        self.assertEqual(graph.effective_mbps(2, 1), 1.0)
        self.assertAlmostEqual(graph.utilization(1, 2), 0.5)
        graph.release_reserved(1, 2, 2.0)
        self.assertEqual(graph.link(1, 2).reserved_mbps(1, 2), 3.0)
        graph.release_reserved(1, 2, 100.0)
        self.assertEqual(graph.link(1, 2).reserved_mbps(1, 2), 0.0)

    def test_host_link_is_in_graph(self):
        graph = random_connected_graph(1, n_switches=4, extra_edges=1)
        host_links = graph.host_links()
        self.assertEqual(len(host_links), 4)
        self.assertTrue(host_links[0].kind == "host")
        for host in ("h1", "h2", "h3", "h4"):
            self.assertIn(host, graph.nodes())
            self.assertTrue(any(isinstance(nbr, int)
                                for nbr in graph.neighbors(host)))

    def test_load_does_not_change_version(self):
        graph = random_connected_graph(2, n_switches=4)
        version = graph.version
        graph.set_measured(1, 2, 4.0)
        graph.add_reserved(1, 2, 2.0)
        self.assertEqual(graph.version, version)

    def test_from_topology_snapshot(self):
        snapshot = {
            "nodes": [
                {"id": "s1", "type": "switch", "dpid": 1},
                {"id": "s2", "type": "switch", "dpid": 2},
            ],
            "links": [{
                "type": "switch", "src_dpid": 1, "dst_dpid": 2,
                "capacity_mbps": 10, "weight": 1.0,
            }],
            "hosts": [
                {"id": "h1", "name": "h1", "switch": "s1"},
                {"id": "h2", "name": "h2", "switch": "s2"},
            ],
        }
        graph = NetworkGraph.from_topology(snapshot)
        self.assertEqual(set(graph.switch_nodes()), {1, 2})
        self.assertIsNotNone(graph.link(1, 2))
        self.assertIsNotNone(graph.link("h1", 1))
        self.assertIsNotNone(graph.link("h2", 2))
        self.assertEqual(graph.link("h1", 1).kind, "host")

    def test_max_and_avg_utilization(self):
        graph = NetworkGraph()
        graph.add_link(1, 2)
        graph.add_link(2, 3)
        graph.set_measured(1, 2, 5.0)
        graph.set_measured(2, 3, 10.0)
        self.assertAlmostEqual(graph.max_utilization(), 1.0)
        self.assertAlmostEqual(graph.avg_utilization(), 0.375)

    def test_node_helpers(self):
        self.assertEqual(normalize_node("s12"), 12)
        self.assertEqual(normalize_node(12), 12)
        self.assertEqual(normalize_node("h1"), "h1")
        self.assertLess(node_sort_key(99), node_sort_key("h1"))
        self.assertEqual(display_node(3), "s3")
        self.assertEqual(display_node("h1"), "h1")

    def test_invalid_links(self):
        graph = NetworkGraph()
        with self.assertRaises(ValueError):
            graph.add_link(1, 1)
        with self.assertRaises(ValueError):
            Link(1, 2, capacity_mbps=0)


if __name__ == "__main__":
    unittest.main()
