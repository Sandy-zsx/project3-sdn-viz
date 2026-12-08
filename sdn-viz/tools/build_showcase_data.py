#!/usr/bin/env python3
"""Build the offline P3 showcase bundle from real P3 scenario data.

Reads (read-only):
  /home/lab/project3/results/scenarios/{heavy_4x4,light_4x4}.json
  /home/lab/sdn-viz/topology_specs/{p3_grid4x4,p3_dumbbell,p3_funnel_single_sink,
                                   random20,demo_custom_trap}.json

random20 是仓库里已有的异构链路 spec（1/100 Mbps），仅作为算法演示拓扑
打包，不附带任何伪造历史；P3 三个 spec 的链路参数本身是均匀的。

Writes static/data/p3_showcase/{index.json,specs/,history/}.
Never invents data; the P3 4-switch dumbbell scenario is intentionally excluded.
"""
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
P3 = Path("/home/lab/project3")
OUT = ROOT / "static" / "data" / "p3_showcase"
SCENARIOS = {
    "grid_heavy": P3 / "results/scenarios/heavy_4x4.json",
    "grid_light": P3 / "results/scenarios/light_4x4.json",
}
SPECS = ("p3_grid4x4", "p3_dumbbell", "p3_funnel_single_sink",
         "random20", "demo_custom_trap")


def signature(nodes, links):
    items = []
    for n in nodes:
        items.append([str(n.get("name") or n.get("id")), str(n.get("type"))])
    items.sort()
    pairs = []
    for l in links:
        a = str(l.get("a") or l.get("src"))
        b = str(l.get("b") or l.get("dst"))
        cap = l.get("bw", l.get("capacity_mbps"))
        try:
            cap = round(float(cap), 3)
        except (TypeError, ValueError):
            cap = None
        pairs.append([min(a, b), max(a, b), cap])
    pairs.sort()
    payload = {"nodes": items, "links": pairs}
    return "sha256:" + hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"),
                   ensure_ascii=False).encode()).hexdigest()


def spec_nodes(spec):
    return [{"name": s["name"], "type": "switch"} for s in spec["switches"]] + \
           [{"name": h["name"], "type": "host"} for h in spec["hosts"]]


def spec_links(spec):
    return [{"a": l["a"], "b": l["b"], "bw": l["bw"]} for l in spec["links"]]


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def dump(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    specs = {}
    for name in SPECS:
        spec = load(ROOT / "topology_specs" / (name + ".json"))
        specs[name] = spec
        dump(OUT / "specs" / (name + ".json"), spec)

    scen = {}
    summaries = {}
    for key, path in SCENARIOS.items():
        data = load(path)
        # strip absolute provenance paths; keep real nodes/links/samples
        data.pop("trace", None)
        for strat in (data.get("strategies") or {}).values():
            summary = strat.get("summary") or {}
            summary.pop("csv", None)
        data["topology_id"] = "p3_grid4x4"
        data["load"] = "heavy" if key == "grid_heavy" else "light"
        data["topology_signature"] = signature(data.get("nodes") or [],
                                              data.get("links") or [])
        scen[key] = data
        summaries[data["load"]] = {}
        for strategy, payload in (data.get("strategies") or {}).items():
            summary = (payload or {}).get("summary") or {}
            summaries[data["load"]][strategy] = {
                key: summary.get(key)
                for key in ("peak_max_util", "mean_max_util", "mean_avg_util",
                            "mean_hops", "mean_switch_hops", "overcommit_flows",
                            "compute_p95_ms", "skipped", "errors")
            }
        dump(OUT / "history" / (key + ".json"), data)

    dump(OUT / "history" / "summary_grid.json", {
        "topology_id": "p3_grid4x4",
        "source": "P3 results/scenarios (captured real runs)",
        "signature": scen["grid_heavy"]["topology_signature"],
        "loads": summaries,
    })

    grid_sig = scen["grid_heavy"]["topology_signature"]
    topologies = [
        {
            "id": "p3_grid4x4",
            "name": "P3 4×4 网格",
            "spec": "specs/p3_grid4x4.json",
            "signature": grid_sig,
            "capabilities": {"algorithm": True, "compare": True,
                             "limitation": False},
            "history": [
                {"kind": "scenario", "load": "heavy",
                 "file": "history/grid_heavy.json",
                 "label": "P3 重载 4×4（真实采集）"},
                {"kind": "scenario", "load": "light",
                 "file": "history/grid_light.json",
                 "label": "P3 轻载 4×4（真实采集）"},
            ],
        },
        {
            "id": "p3_dumbbell",
            "name": "P3 8 交换机哑铃",
            "spec": "specs/p3_dumbbell.json",
            "signature": signature(spec_nodes(specs["p3_dumbbell"]),
                                   spec_links(specs["p3_dumbbell"])),
            "capabilities": {"algorithm": True, "compare": True,
                             "limitation": False},
            "history": [],
            "live_only": True,
            "notes": "P3 历史 dumbbell 是 4 交换机，与 8 台拓扑不匹配，未打包；"
                     "本机压测采集后才会出现历史数据。",
        },
        {
            "id": "p3_funnel_single_sink",
            "name": "P3 单出口漏斗",
            "spec": "specs/p3_funnel_single_sink.json",
            "signature": signature(spec_nodes(specs["p3_funnel_single_sink"]),
                                   spec_links(specs["p3_funnel_single_sink"])),
            "capabilities": {"algorithm": True, "compare": False,
                             "limitation": False},
            "history": [],
            "notes": "T35 的一键录制后端仍保留，但展示页不再显示录制入口；"
                     "局限分析使用 demo_custom_trap 的算法推演。",
        },
        {
            "id": "demo_custom_trap",
            "name": "CUSTOM 贪心陷阱 · 6 交换机",
            "spec": "specs/demo_custom_trap.json",
            "signature": signature(spec_nodes(specs["demo_custom_trap"]),
                                   spec_links(specs["demo_custom_trap"])),
            "capabilities": {"algorithm": True, "compare": True,
                             "limitation": True},
            "history": [],
            "demo_only": True,
            "limitation": {
                "file": "limitation/custom_greedy_trap.json",
                "label": "CUSTOM 贪心陷阱 · 算法推演",
                "source": "p3_simulation",
                "strategy": "custom",
                "kind": "flow_analysis",
            },
            "notes": "演示拓扑；局限分析/对比均为 P3 算法逐流推演，非实测利用率。",
        },
        {
            "id": "random20",
            "name": "异构链路示例 random20",
            "spec": "specs/random20.json",
            "signature": signature(spec_nodes(specs["random20"]),
                                   spec_links(specs["random20"])),
            "capabilities": {"algorithm": True, "compare": False,
                             "limitation": False},
            "history": [],
            "demo_only": True,
            "notes": "非 P3 采集拓扑；含 1/100 Mbps 异构链路，仅用于展示"
                     "静态边权差异与 Kruskal 的真实选边。",
        },
    ]
    dump(OUT / "index.json", {
        "version": 1,
        "generated_from": "P3 results/scenarios + sdn-viz topology_specs",
        "notice": "Offline showcase data; not live data.",
        "limitation_default": {
            "topology_id": "demo_custom_trap",
            "file": "limitation/custom_greedy_trap.json",
        },
        "topologies": topologies,
    })
    print("showcase bundle written:", OUT)


if __name__ == "__main__":
    main()
