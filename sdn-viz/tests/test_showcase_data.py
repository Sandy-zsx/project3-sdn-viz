#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T32：校验收录进仓库的 P3 展示离线数据包。"""
import hashlib
import json
import os
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "static" / "data" / "p3_showcase"


def load(rel):
    with open(DATA / rel, encoding="utf-8") as fh:
        return json.load(fh)


def signature(nodes, links):
    items = sorted([str(n.get("name") or n.get("id")),
                    str(n.get("type"))] for n in nodes)
    pairs = []
    for link in links:
        a = str(link.get("a") or link.get("src"))
        b = str(link.get("b") or link.get("dst"))
        cap = link.get("bw", link.get("capacity_mbps"))
        try:
            cap = round(float(cap), 3)
        except (TypeError, ValueError):
            cap = None
        pairs.append([min(a, b), max(a, b), cap])
    payload = {"nodes": items, "links": sorted(pairs)}
    return "sha256:" + hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"),
                   ensure_ascii=False).encode()).hexdigest()


def spec_as_parts(spec):
    nodes = [{"name": s["name"], "type": "switch"} for s in spec["switches"]]
    nodes += [{"name": h["name"], "type": "host"} for h in spec["hosts"]]
    links = [{"a": l["a"], "b": l["b"], "bw": l["bw"]} for l in spec["links"]]
    return nodes, links


class ShowcaseDataTest(unittest.TestCase):
    def test_manifest_files_exist(self):
        index = load("index.json")
        self.assertEqual(index["version"], 1)
        for topo in index["topologies"]:
            self.assertTrue((DATA / topo["spec"]).exists(), topo["id"])
            for item in topo.get("history") or []:
                self.assertTrue((DATA / item["file"]).exists(), item["file"])
            limitation = topo.get("limitation")
            if limitation:
                self.assertTrue((DATA / limitation["file"]).exists(),
                                limitation["file"])

    def test_signatures_match_specs(self):
        index = load("index.json")
        by_id = {t["id"]: t for t in index["topologies"]}
        for topo in index["topologies"]:
            spec = load(topo["spec"])
            nodes, links = spec_as_parts(spec)
            self.assertEqual(topo["signature"], signature(nodes, links),
                             topo["id"])
        heavy = load("history/grid_heavy.json")
        self.assertEqual(heavy["topology_signature"],
                         by_id["p3_grid4x4"]["signature"])
        light = load("history/grid_light.json")
        self.assertEqual(light["topology_signature"],
                         by_id["p3_grid4x4"]["signature"])

    def test_grid_history_shape(self):
        for name in ("grid_heavy", "grid_light"):
            data = load("history/" + name + ".json")
            self.assertEqual(len(data["nodes"]), 20)
            self.assertEqual(len(data["links"]), 28)
            self.assertEqual(set(data["strategies"]),
                             {"spf", "mst", "custom"})
            for strategy in data["strategies"].values():
                samples = strategy["samples"]
                self.assertGreater(len(samples), 0)
                self.assertEqual(set(samples[0]["links"]),
                                 {l["id"] for l in data["links"]})

    def test_summary_grid_has_real_metrics(self):
        summary = load("history/summary_grid.json")
        heavy = summary["loads"]["heavy"]
        self.assertIsNotNone(heavy["spf"]["peak_max_util"])
        self.assertIsNotNone(heavy["spf"]["mean_avg_util"])
        self.assertIsNotNone(heavy["spf"]["mean_hops"])
        self.assertGreater(heavy["spf"]["peak_max_util"], 0)

    def test_no_four_switch_dumbbell_history(self):
        index = load("index.json")
        dumbbell = [t for t in index["topologies"]
                    if t["id"] == "p3_dumbbell"][0]
        self.assertEqual(dumbbell["history"], [])
        self.assertTrue(dumbbell.get("live_only"))
        for path in DATA.rglob("*.json"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("/home/lab/project3", text, path.name)

    def test_funnel_limitation_is_live_only_not_faked(self):
        index = load("index.json")
        funnel = [t for t in index["topologies"]
                  if t["id"] == "p3_funnel_single_sink"][0]
        self.assertEqual(funnel["history"], [])
        limitation = funnel.get("limitation")
        if limitation:
            # 只有 T35 本机真实录制可以写入 funnel 局限回放；
            # 不允许出现打包的伪造/预置 funnel 数据。
            self.assertEqual(limitation.get("source"), "local")
            self.assertTrue(funnel["capabilities"]["limitation"])
            data = load(limitation["file"])
            self.assertEqual(data.get("source"), "live_recording")
            self.assertGreater(len(data.get("samples") or []), 0)
        else:
            self.assertFalse(funnel["capabilities"]["limitation"])

    def test_grid_limitation_is_not_the_showcase_scene(self):
        index = load("index.json")
        grid = [t for t in index["topologies"]
                if t["id"] == "p3_grid4x4"][0]
        self.assertFalse(grid["capabilities"]["limitation"])
        self.assertNotIn("limitation", grid)
        self.assertEqual(index["limitation_default"]["topology_id"],
                         "demo_custom_trap")

    def test_custom_trap_flow_analysis_shape(self):
        index = load("index.json")
        demo = [t for t in index["topologies"]
                if t["id"] == "demo_custom_trap"][0]
        self.assertTrue(demo["demo_only"])
        self.assertTrue(demo["capabilities"]["limitation"])
        data = load(demo["limitation"]["file"])
        self.assertEqual(data["kind"], "flow_analysis")
        self.assertEqual(data["source"], "p3_algorithm_simulation")
        self.assertIn("非实测", data["notice"])
        self.assertEqual(data["topology_id"], "demo_custom_trap")
        self.assertEqual(len(data["flows"]), 3)
        self.assertEqual(data["samples"],
                         data["strategies"][data["default_strategy"]]["steps"])
        custom = data["strategies"]["custom"]
        self.assertEqual(len(custom["steps"]), 4)
        self.assertEqual(custom["steps"][0]["flow_label"], "初始 · 空闲")
        self.assertEqual(custom["steps"][2]["switch_path"],
                         ["s1", "s3", "s4", "s5", "s6"])
        self.assertEqual(custom["steps"][3]["links"]["s4|s5"], 110.0)
        self.assertEqual(custom["summary"]["overcommit_flows"], 1)
        self.assertEqual(data["strategies"]["spf"]["summary"]["peak_max_util"],
                         90.0)
        self.assertEqual(data["strategies"]["mst"]["summary"]["peak_max_util"],
                         90.0)
        self.assertNotIn("s5-s6", [
            "-".join(edge)
            for edge in data["strategies"]["mst"]["summary"]["tree_edges"]])
        self.assertIn("110", json.dumps(data["knowledge"], ensure_ascii=False))

    def test_heterogeneous_demo_has_no_history(self):
        index = load("index.json")
        demo = [t for t in index["topologies"]
                if t["id"] == "random20"][0]
        self.assertTrue(demo.get("demo_only"))
        self.assertEqual(demo["history"], [])
        spec = load(demo["spec"])
        bandwidths = {round(float(l["bw"]), 3) for l in spec["links"]}
        self.assertGreater(len(bandwidths), 1, "demo needs heterogeneous bw")


if __name__ == "__main__":
    unittest.main()
