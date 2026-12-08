# -*- coding: utf-8 -*-
"""M7：trace 确定性、汇总统计、SVG/Markdown 生成（离线）。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from types import SimpleNamespace

import config
from benchmarks import experiment_compare as ec
from benchmarks import trace_gen
from ryu_app.graph import NetworkGraph
from ryu_app.route_service import RouteService


class TestTraceGen(unittest.TestCase):
    def test_same_seed_is_identical(self):
        first = trace_gen.generate_trace(20261114, "small", 20)
        second = trace_gen.generate_trace(20261114, "small", 20)
        self.assertEqual(trace_gen.trace_hash(first),
                         trace_gen.trace_hash(second))
        self.assertEqual(first, second)

    def test_profile_bounds_and_distinct_hosts(self):
        trace = trace_gen.generate_trace(20261114, "small", 50)
        profile = config.get_profile("small")
        self.assertEqual(len(trace["flows"]), 50)
        times = []
        for flow in trace["flows"]:
            self.assertNotEqual(flow["src"], flow["dst"])
            self.assertIn(flow["src"], config.HOST_ADDR)
            self.assertGreaterEqual(flow["rate_mbps"],
                                    profile["flow_rate_mbps"][0])
            self.assertLessEqual(flow["rate_mbps"],
                                 profile["flow_rate_mbps"][1])
            self.assertGreater(flow["duration_s"], 0)
            times.append(flow["t"])
        self.assertEqual(times, sorted(times))

    def test_rate_override_for_light_scenario(self):
        trace = trace_gen.generate_trace(20261114, "small", 12,
                                         rate_bounds=(1.0, 4.0))
        self.assertEqual(trace["rate_bounds_mbps"], [1.0, 4.0])
        rates = [flow["rate_mbps"] for flow in trace["flows"]]
        self.assertGreaterEqual(min(rates), 1.0)
        self.assertLessEqual(max(rates), 4.0)
        again = trace_gen.generate_trace(20261114, "small", 12,
                                         rate_bounds=(1.0, 4.0))
        self.assertEqual(trace_gen.trace_hash(trace),
                         trace_gen.trace_hash(again))

    def test_write_is_atomic_and_hash_stable(self):
        trace = trace_gen.generate_trace(20261114, "small", 10)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "trace.json")
            first = trace_gen.write_trace(trace, path)
            second = trace_gen.write_trace(trace, path)
            self.assertEqual(first, second)
            self.assertTrue(os.path.isfile(path))
            self.assertFalse(os.path.exists(path + ".tmp"))


class TestDumbbellScenario(unittest.TestCase):
    def _graph(self):
        graph = NetworkGraph(capacity_mbps=10)
        for a, b in (("s1", "s3"), ("s1", "s2"),
                     ("s2", "s4"), ("s4", "s3")):
            graph.add_link(a, b, capacity_mbps=10, kind="switch")
        for host, switch in (("h1", "s1"), ("h2", "s1"),
                             ("h3", "s3"), ("h4", "s3")):
            graph.add_link(host, switch, capacity_mbps=10, kind="host")
        return graph

    def test_dumbbell_trace_is_fixed_and_deterministic(self):
        first = trace_gen.generate_dumbbell_trace(20261114)
        second = trace_gen.generate_dumbbell_trace(20261114)
        self.assertEqual(trace_gen.trace_hash(first),
                         trace_gen.trace_hash(second))
        self.assertEqual(len(first["flows"]), 5)
        self.assertTrue(all(flow["t"] == 0.0 for flow in first["flows"]))
        self.assertTrue(all(flow["rate_mbps"] == 2.0
                            for flow in first["flows"]))

    def test_custom_lowers_peak_on_dumbbell_core(self):
        trace = trace_gen.generate_dumbbell_trace(20261114)
        peaks = {}
        for strategy in ("spf", "custom"):
            graph = self._graph()
            service = RouteService(graph, strategy=strategy)
            peak = 0.0
            for flow in trace["flows"]:
                result = service.route(
                    flow["src"], flow["dst"],
                    demand_mbps=flow["rate_mbps"])
                self.assertTrue(result["ok"], result)
                peak = max(peak, result["max_utilization"])
                for u, v in zip(result["path"], result["path"][1:]):
                    graph.add_reserved(u, v, flow["rate_mbps"])
            peaks[strategy] = peak
        self.assertGreater(peaks["spf"], peaks["custom"])
        self.assertLessEqual(peaks["custom"], 0.85)

    def test_dumbbell_topology_shape(self):
        from topo.topo_project3 import (MININET_AVAILABLE,
                                        Project3DumbbellTopo,
                                        DUMBBELL_SWITCHES)
        if not MININET_AVAILABLE:
            self.skipTest("需要系统 Mininet（PYTHONPATH）")
        topo = Project3DumbbellTopo(profile="small")
        self.assertEqual(len(topo.switches()), len(DUMBBELL_SWITCHES))
        self.assertEqual(len(topo.hosts()), 4)
        self.assertEqual(len(topo.links()), 8)  # 4 核心 + 4 接入


class TestActiveLinkMetrics(unittest.TestCase):
    def test_peak_and_active_threshold(self):
        samples = [
            {"links": {"a": 10.0, "b": 0.05, "c": 0.0}},
            {"links": {"a": 30.0, "b": 0.05, "c": 0.0}},
        ]
        metrics = ec.aggregate_link_peak_metrics(samples)
        self.assertEqual(metrics["peak_max_util"], 30.0)
        # 0.05 不算 active（严格大于），只有 a 一条
        self.assertEqual(metrics["active_links"], 1)
        self.assertAlmostEqual(metrics["mean_active_link_peak_util"], 30.0)

    def test_no_active_links(self):
        metrics = ec.aggregate_link_peak_metrics(
            [{"links": {"a": 0.0}}])
        self.assertEqual(metrics["peak_max_util"], 0.0)
        self.assertEqual(metrics["active_links"], 0)
        self.assertEqual(metrics["mean_active_link_peak_util"], 0.0)


class TestScenarioCapture(unittest.TestCase):
    def test_write_scenario_and_index(self):
        trace = trace_gen.generate_trace(20261114, "small", 2)
        rows = [{"strategy": "spf", "ts": 1000.0 + i,
                 "max_util": value, "avg_util": value / 2,
                 "active_flows": 1, "links": {"s1-s2": value}}
                for i, value in enumerate((10.0, 30.0))]
        item = {
            "strategy": "spf", "round": 1,
            "summary": {"peak_max_util": 30.0},
            "rows": rows, "flows": {},
            "topology": {
                "nodes": [{"id": "s1", "type": "switch"}],
                "links": [{"id": "s1-s2", "src": "s1", "dst": "s2"}],
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            args = SimpleNamespace(
                scenario_dir=tmp, scenario_id="heavy_4x4",
                scenario_name="重载 4×4", topology_name="grid",
                profile="small", seed=20261114)
            ec.write_scenario(args, "trace.json", trace, [item])
            path = os.path.join(tmp, "heavy_4x4.json")
            payload = json.load(open(path, encoding="utf-8"))
            self.assertEqual(payload["id"], "heavy_4x4")
            self.assertEqual(payload["strategies"]["spf"]["samples"][0]["t"],
                             0.0)
            self.assertEqual(
                payload["strategies"]["spf"]["samples"][1]["links"]["s1-s2"],
                30.0)
            summary = payload["strategies"]["spf"]["summary"]
            self.assertEqual(summary["peak_max_util"], 30.0)
            self.assertEqual(summary["active_links"], 1)
            self.assertEqual(summary["mean_active_link_peak_util"], 30.0)
            index = json.load(open(os.path.join(tmp, "index.json"),
                                   encoding="utf-8"))
            self.assertEqual(index["scenarios"][0]["id"], "heavy_4x4")


class TestSummaryArtifacts(unittest.TestCase):
    def _rounds(self):
        trace = trace_gen.generate_trace(20261114, "small", 3)
        rows = [{"strategy": "spf", "ts": 1000.0 + i,
                 "max_util": value, "avg_util": value / 2,
                 "active_flows": 1}
                for i, value in enumerate((10.0, 40.0, 20.0, 5.0))]
        flows = {"tr00001": {"flow_id": "tr00001", "strategy": "spf",
                             "hops": 7, "compute_ms": 0.2,
                             "overcommit": False, "switch_hops": 7}}
        base = {
            "strategy": "spf", "round": 1, "started_at": "t0",
            "ended_at": "t1", "trace_hash": "hash",
            "reset_util_before": 1.0, "final_util": 1.0,
            "samples": 4, "peak_max_util": 40.0, "p95_max_util": 40.0,
            "mean_max_util": 18.75, "mean_avg_util": 9.375,
            "flows_seen": 1, "mean_hops": 7.0, "mean_switch_hops": 7.0,
            "overcommit_flows": 0, "compute_p50_ms": 0.2,
            "compute_p95_ms": 0.2, "compute_mean_ms": 0.2,
            "skipped": 0, "errors": [], "ok": True,
            "rows": rows, "flows": flows,
        }
        other = dict(base)
        other["strategy"] = "custom"
        other["peak_max_util"] = 30.0
        other["peak_change_vs_spf_pct"] = -25.0
        return trace, [base, other]

    def test_p95_nearest_rank(self):
        self.assertEqual(ec.p95([]), 0.0)
        self.assertEqual(ec.p95([1, 2, 3, 4]), 4)
        self.assertEqual(ec.p95([1, 2, 100]), 100)

    def test_summary_and_artifacts(self):
        trace, rounds = self._rounds()
        summary = ec.build_summary("trace.json", trace, rounds)
        self.assertEqual(summary["trace_hash"],
                         trace_gen.trace_hash(trace))
        self.assertEqual(summary["comparison"]["spf"]["peak_max_util"],
                         40.0)
        with tempfile.TemporaryDirectory() as tmp:
            svg = os.path.join(tmp, "x.svg")
            md = os.path.join(tmp, "x.md")
            ec.write_svg(svg, rounds)
            ec.write_markdown(md, summary)
            svg_text = open(svg, encoding="utf-8").read()
            self.assertIn("<svg", svg_text)
            self.assertIn('width="100%"', svg_text)
            self.assertNotIn("%%", svg_text)
            text = open(md, encoding="utf-8").read()
            self.assertIn("CUSTOM 峰值", text)
            self.assertIn("SPF", text)


if __name__ == "__main__":
    unittest.main()
