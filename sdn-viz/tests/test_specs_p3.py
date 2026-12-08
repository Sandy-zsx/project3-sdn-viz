#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T22：P3 预置拓扑 spec 与静态预检。"""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import topology_spec as ts
from backend.topology_service import TopologyService

SPEC_DIR = Path(__file__).resolve().parents[1] / "topology_specs"

EXPECTED = {
    "p3_grid4x4": (16, 4, 28, 24, 64),
    "p3_dumbbell": (8, 4, 12, 8, 32),
    "p3_funnel_single_sink": (6, 4, 9, 5, 24),
}


def load(name):
    with open(SPEC_DIR / (name + ".json"), encoding="utf-8") as fh:
        return ts.normalize_spec(json.load(fh))


class P3SpecFilesTest(unittest.TestCase):
    def test_shapes_and_default_flow_expectation(self):
        for name, (n_sw, n_host, n_link, n_sw_link, flows) in EXPECTED.items():
            spec = load(name)
            self.assertEqual(len(spec["switches"]), n_sw, name)
            self.assertEqual(len(spec["hosts"]), n_host, name)
            self.assertEqual(len(spec["links"]), n_link, name)
            self.assertEqual(len(ts.switch_switch_links(spec)), n_sw_link, name)
            self.assertEqual(4 * len(spec["switches"]), flows, name)

    def test_hosts_match_p3_config(self):
        for name in EXPECTED:
            spec = load(name)
            hosts = {h["name"]: h for h in spec["hosts"]}
            for host, mac in ts.P3_REQUIRED_HOSTS.items():
                self.assertIn(host, hosts, name)
                self.assertEqual(hosts[host]["mac"], mac, name)
                self.assertEqual(hosts[host]["ip"],
                                 "10.0.0.%s/24" % host[1:], name)

    def test_all_links_are_ten_mbps(self):
        for name in EXPECTED:
            spec = load(name)
            for link in spec["links"]:
                self.assertAlmostEqual(link["bw"], 10.0, places=6, msg=name)

    def test_grid_host_attachment_matches_p3(self):
        spec = load("p3_grid4x4")
        mapping = ts.host_switch_map(spec)
        self.assertEqual(mapping["h1"][0], "s1")
        self.assertEqual(mapping["h2"][0], "s4")
        self.assertEqual(mapping["h3"][0], "s13")
        self.assertEqual(mapping["h4"][0], "s16")

    def test_dumbbell_links(self):
        spec = load("p3_dumbbell")
        pairs = {tuple(sorted((l["a"], l["b"])))
                 for l in ts.switch_switch_links(spec)}
        self.assertEqual(pairs, {
            ("s1", "s2"), ("s1", "s3"), ("s2", "s4"), ("s3", "s7"),
            ("s7", "s8"), ("s5", "s8"), ("s4", "s6"), ("s5", "s6"),
        })
        mapping = ts.host_switch_map(spec)
        self.assertEqual(mapping["h1"][0], "s1")
        self.assertEqual(mapping["h2"][0], "s1")
        self.assertEqual(mapping["h3"][0], "s6")
        self.assertEqual(mapping["h4"][0], "s6")

    def test_dumbbell_has_short_and_long_core_paths(self):
        spec = load("p3_dumbbell")
        pairs = {tuple(sorted((l["a"], l["b"])))
                 for l in ts.switch_switch_links(spec)}
        # 主核心 s2-s4；备核心 s3-s7-s8-s5
        self.assertIn(("s2", "s4"), pairs)
        self.assertIn(("s3", "s7"), pairs)
        self.assertIn(("s7", "s8"), pairs)
        self.assertIn(("s5", "s8"), pairs)

    def test_funnel_has_single_h4_egress(self):
        spec = load("p3_funnel_single_sink")
        mapping = ts.host_switch_map(spec)
        self.assertEqual(mapping["h4"][0], "s6")
        # h4 只接一台交换机，且 s6 只有 s5-s6 与 h4 两条链路
        s6_links = [l for l in spec["links"]
                    if l["a"] == "s6" or l["b"] == "s6"]
        self.assertEqual(len(s6_links), 2)

    def test_static_precheck_true(self):
        for name in EXPECTED:
            result = ts.p3_static_check(load(name))
            self.assertTrue(result["capable"], result["reason"])

    def test_demo_custom_trap_is_p3_static_capable(self):
        spec = load("demo_custom_trap")
        result = ts.p3_static_check(spec)
        self.assertTrue(result["capable"], result["reason"])

    def test_static_precheck_rejects_random20_and_grid20(self):
        for name in ("random20", "grid20"):
            with open(SPEC_DIR / (name + ".json"), encoding="utf-8") as fh:
                spec = ts.normalize_spec(json.load(fh))
            result = ts.p3_static_check(spec)
            self.assertFalse(result["capable"], name)
            self.assertIn("10 Mbps", result["reason"], name)

    def test_missing_host_reason(self):
        raw = load("p3_dumbbell")
        raw["hosts"] = [h for h in raw["hosts"] if h["name"] != "h2"]
        # 去掉 h2 后 h2 链路变成悬空，normalize 会报错；这里只测预检
        result = ts.p3_static_check(raw)
        self.assertFalse(result["capable"])
        self.assertIn("h2", result["reason"])


class P3LibraryInfoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sdnviz-p3-specs-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for name in EXPECTED:
            shutil.copy(SPEC_DIR / (name + ".json"),
                        os.path.join(self.tmp, name + ".json"))

    def test_list_and_info_expose_p3_fields(self):
        service = TopologyService(
            spec_path=os.path.join(self.tmp, "p3_grid4x4.json"),
            spec_dir=self.tmp,
            baseline_path=os.path.join(self.tmp, "p3_grid4x4.json"))
        listing = service.list_specs()
        by_file = {item["file"]: item for item in listing["files"]}
        grid = by_file["p3_grid4x4.json"]
        self.assertTrue(grid["p3_capable"])
        self.assertIn("满足", grid["p3_reason"])
        dumb = by_file["p3_dumbbell.json"]
        self.assertTrue(dumb["p3_capable"])
        self.assertEqual(dumb["summary"]["n_links"], 12)

    def test_invalid_file_has_p3_defaults(self):
        bad = os.path.join(self.tmp, "bad.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        service = TopologyService(
            spec_path=os.path.join(self.tmp, "p3_grid4x4.json"),
            spec_dir=self.tmp,
            baseline_path=os.path.join(self.tmp, "p3_grid4x4.json"))
        info = {item["file"]: item for item in service.list_specs()["files"]}
        self.assertFalse(info["bad.json"]["valid"])
        self.assertFalse(info["bad.json"]["p3_capable"])
        self.assertIsNone(info["bad.json"]["p3_reason"])


if __name__ == "__main__":
    unittest.main()
