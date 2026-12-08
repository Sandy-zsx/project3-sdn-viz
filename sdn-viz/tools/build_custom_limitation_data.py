#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the CUSTOM greedy-trap limitation analysis from P3 algorithms.

This is an offline *algorithm simulation*, not iperf/port measurement:
it imports the real P3 modules (``ryu_app.algorithms.residual/spf/mst`` and
``RouteService``), runs three flows in order, and records the resulting
reservations and per-link utilization. The generated JSON is labelled
``p3_algorithm_simulation`` / ``非实测``.

Scenario (topology_specs/demo_custom_trap.json, all links 10 Mbps):

    h1--s1--s2--s6--h3       X: 2-switch-hop short path
         |       |
        s3--s4--s5           Y: 4-switch-hop detour
             |   |
            h2  h4

    F0 h1->h3 4 Mbps, F1 h1->h3 5 Mbps, F2 h2->h4 6 Mbps

CUSTOM moves F1 to Y to avoid X at 90%, but Y's s4-s5 is F2's only exit;
F2 then overcommits s4-s5 at 110%. SPF/MST keep F1 on X and stay at 90%.
No files in /home/lab/project3 are modified.
"""
import copy
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from topology_spec import normalize_spec, topology_signature  # noqa: E402

P3_ROOT = Path(os.environ.get("P3_ROOT", "/home/lab/project3"))
SPEC_PATH = ROOT / "topology_specs" / "demo_custom_trap.json"
OUT = ROOT / "static" / "data" / "p3_showcase"
INDEX = OUT / "index.json"
ANALYSIS = OUT / "limitation" / "custom_greedy_trap.json"
BUNDLED_SPEC = OUT / "specs" / "demo_custom_trap.json"

FLOWS = [
    {"id": "F0", "t": 0.0, "src": "h1", "dst": "h3", "demand_mbps": 4.0},
    {"id": "F1", "t": 2.0, "src": "h1", "dst": "h3", "demand_mbps": 5.0},
    {"id": "F2", "t": 4.0, "src": "h2", "dst": "h4", "demand_mbps": 6.0},
]
STRATEGIES = ("spf", "mst", "custom")


def pair(a, b):
    a, b = str(a), str(b)
    return a + "|" + b if a <= b else b + "|" + a


def dump(path, obj, indent=2):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=indent)
        fh.write("\n")
    os.replace(tmp, path)


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _load_p3():
    p3 = str(P3_ROOT.resolve())
    if "config" in sys.modules:
        cfg_file = getattr(sys.modules["config"], "__file__", "") or ""
        if not cfg_file.startswith(p3 + os.sep):
            raise SystemExit(
                "config 已被 sdn-viz 导入（%s）；请在全新进程运行本脚本，"
                "或先 unset PYTHONPATH 中的 sdn-viz 根目录。" % cfg_file)
    if p3 not in sys.path:
        sys.path.insert(0, p3)
    import config as p3config  # noqa: F401
    from ryu_app.graph import NetworkGraph
    from ryu_app.route_service import RouteService
    from ryu_app.algorithms import mst as mst_mod
    return NetworkGraph, RouteService, mst_mod, p3config


def build_graph(spec, NetworkGraph):
    graph = NetworkGraph(capacity_mbps=10)
    name_to_node = {}
    for sw in spec["switches"]:
        node = int(sw["dpid"])
        name_to_node[sw["name"]] = node
        graph.add_node(node)
    for host in spec["hosts"]:
        name_to_node[host["name"]] = host["name"]
        graph.add_node(host["name"])
    node_to_name = {v: k for k, v in name_to_node.items()}
    for link in spec["links"]:
        a = name_to_node[link["a"]]
        b = name_to_node[link["b"]]
        kind = "host" if isinstance(a, str) or isinstance(b, str) else "switch"
        graph.add_link(a, b, capacity_mbps=float(link["bw"]),
                       weight=1.0, kind=kind)
    return graph, name_to_node, node_to_name


def snapshot(graph, node_to_name):
    links = {}
    over = []
    for link in graph.edges():
        a = node_to_name[link.a]
        b = node_to_name[link.b]
        u = max(graph.utilization(link.a, link.b),
                graph.utilization(link.b, link.a)) * 100.0
        key = pair(a, b)
        links[key] = round(u, 3)
        load = max(link.effective_mbps(link.a, link.b),
                   link.effective_mbps(link.b, link.a))
        if load > link.capacity_mbps + 1e-9:
            over.append({
                "a": a, "b": b,
                "util": round(u, 3),
                "load_mbps": round(load, 3),
                "capacity_mbps": round(link.capacity_mbps, 3),
            })
    values = list(links.values())
    return {
        "links": dict(sorted(links.items())),
        "max_util": round(max(values), 3) if values else 0.0,
        "avg_util": round(sum(values) / len(values), 3) if values else 0.0,
        "overcommit_links": over,
    }


def run_strategy(spec, strategy, NetworkGraph, RouteService, mst_mod):
    graph, name_to_node, node_to_name = build_graph(spec, NetworkGraph)
    service = RouteService(graph, strategy=strategy)
    initial = snapshot(graph, node_to_name)
    steps = [{
        "flow_index": -1,
        "flow_id": None,
        "t": 0.0,
        "flow_label": "初始 · 空闲",
        "path": [],
        "switch_path": [],
        "switch_hops": 0,
        "demand_mbps": 0.0,
        "max_util": initial["max_util"],
        "avg_util": initial["avg_util"],
        "active_flows": 0,
        "overcommit": False,
        "overcommit_flows": 0,
        "overcommit_links": [],
        "links": initial["links"],
        "note": "初始：所有链路空闲。",
    }]
    overcommit_flows = 0
    peak = {}
    peak_capacity = {}
    peak_at = {}
    for index, flow in enumerate(FLOWS):
        result = service.route(flow["src"], flow["dst"],
                               demand_mbps=flow["demand_mbps"])
        if not result.get("ok"):
            raise SystemExit("%s 无法路由 %s: %s"
                             % (strategy, flow["id"],
                                result.get("message") or result))
        path_names = list(result["path"])
        switch_path = list(result.get("switch_path") or [])
        # Reserve on the underlying graph; route payload uses display names.
        nodes = [name_to_node[name] for name in path_names]
        for u, v in zip(nodes, nodes[1:]):
            graph.add_reserved(u, v, flow["demand_mbps"])
        snap = snapshot(graph, node_to_name)
        if result.get("overcommit"):
            overcommit_flows += 1
        for key, value in snap["links"].items():
            if value > peak.get(key, -1):
                peak[key] = value
                peak_at[key] = flow["id"]
        for link in spec["links"]:
            key = pair(link["a"], link["b"])
            peak_capacity.setdefault(key, float(link["bw"]))
        note = ""
        if flow["id"] == "F0":
            note = "F0 走 X；三种策略相同。"
        elif flow["id"] == "F1" and strategy == "custom":
            note = "F1 改走 Y；Y 内部 50%，两端 h1-s1/s6-h3 仍为 90%。"
        elif flow["id"] == "F1":
            note = "F1 留在 X；X 各段升到 90%。"
        elif flow["id"] == "F2":
            note = ("F2 必经 s4-s5；%s"
                    % ("叠加 F1 后 11/10=110%，该流超卖。"
                       if snap["overcommit_links"] else "s4-s5 只有 60%。"))
        steps.append({
            "flow_index": index,
            "flow_id": flow["id"],
            "t": flow["t"],
            "flow_label": "%s %s→%s %g Mbps"
                          % (flow["id"], flow["src"], flow["dst"],
                             flow["demand_mbps"]),
            "path": path_names,
            "switch_path": switch_path,
            "switch_hops": max(0, len(switch_path) - 1),
            "demand_mbps": flow["demand_mbps"],
            "max_util": snap["max_util"],
            "avg_util": snap["avg_util"],
            "active_flows": index + 1,
            "overcommit": bool(result.get("overcommit")),
            "overcommit_flows": overcommit_flows,
            "overcommit_links": snap["overcommit_links"],
            "links": snap["links"],
            "note": note,
        })
    bottleneck_key = max(peak, key=peak.get) if peak else None
    a, b = bottleneck_key.split("|") if bottleneck_key else ("", "")
    mst_edges = []
    if strategy == "mst":
        tree = service.mst_cache.get()
        mst_edges = sorted([sorted([node_to_name[u], node_to_name[v]])
                            for u, v, _w in tree.edges])
    flow_steps = steps[1:]
    summary = {
        "peak_max_util": max((s["max_util"] for s in flow_steps), default=0.0),
        "mean_max_util": round(sum(s["max_util"] for s in flow_steps)
                               / len(flow_steps), 3) if flow_steps else 0.0,
        "mean_avg_util": round(sum(s["avg_util"] for s in flow_steps)
                               / len(flow_steps), 3) if flow_steps else 0.0,
        "overcommit_flows": overcommit_flows,
        "max_switch_hops": max((s["switch_hops"] for s in flow_steps),
                               default=0),
        "bottleneck": {
            "a": a, "b": b,
            "capacity_mbps": peak_capacity.get(bottleneck_key),
            "peak_util": peak.get(bottleneck_key),
            "at_flow": peak_at.get(bottleneck_key),
        } if bottleneck_key else None,
        "flow_paths": [{
            "flow_id": s["flow_id"],
            "switch_path": s["switch_path"],
            "switch_hops": s["switch_hops"],
        } for s in flow_steps],
    }
    if strategy == "mst":
        summary["tree_edges"] = mst_edges
    labels = {
        "spf": "SPF · Dijkstra 最短路",
        "mst": "MST · Kruskal 生成树",
        "custom": "CUSTOM · 剩余带宽加权",
    }
    return {
        "label": labels[strategy],
        "steps": steps,
        "summary": summary,
    }


def _flow_hops(strategy_data, flow_id):
    for step in strategy_data["steps"]:
        if step["flow_id"] == flow_id:
            return step["switch_hops"]
    return None


def build_payload(spec, p3_modules):
    NetworkGraph, RouteService, mst_mod, p3config = p3_modules
    strategies = {}
    for strategy in STRATEGIES:
        strategies[strategy] = run_strategy(
            spec, strategy, NetworkGraph, RouteService, mst_mod)
    custom = strategies["custom"]
    spf = strategies["spf"]
    mst = strategies["mst"]
    custom_f1 = next(s for s in custom["steps"] if s["flow_id"] == "F1")
    custom_f2 = next(s for s in custom["steps"] if s["flow_id"] == "F2")
    spf_f1 = next(s for s in spf["steps"] if s["flow_id"] == "F1")
    mst_f1 = next(s for s in mst["steps"] if s["flow_id"] == "F1")
    # Self-check against the scenario the page explains.
    expected_y = ["s1", "s3", "s4", "s5", "s6"]
    if custom_f1["switch_path"] != expected_y:
        raise SystemExit("CUSTOM F1 路径不符合预期：%r" % custom_f1["switch_path"])
    if custom_f2["links"].get("s4|s5") != 110.0:
        raise SystemExit("CUSTOM F2 s4|s5 不是 110%%：%r"
                         % custom_f2["links"].get("s4|s5"))
    if custom["summary"]["overcommit_flows"] != 1:
        raise SystemExit("CUSTOM 超卖流数不是 1：%r"
                         % custom["summary"]["overcommit_flows"])
    for name, data, f1 in (("SPF", spf, spf_f1), ("MST", mst, mst_f1)):
        if f1["switch_path"] != ["s1", "s2", "s6"]:
            raise SystemExit("%s F1 未留在 X：%r" % (name, f1["switch_path"]))
        if data["summary"]["peak_max_util"] != 90.0:
            raise SystemExit("%s 峰值不是 90%%：%r"
                             % (name, data["summary"]["peak_max_util"]))
        if data["summary"]["overcommit_flows"] != 0:
            raise SystemExit("%s 出现超卖" % name)
    mst_tree = ["-".join(edge) for edge in mst["summary"].get("tree_edges", [])]
    if "s5-s6" in mst_tree:
        raise SystemExit("MST 树不应包含 s5-s6")
    comparison = []
    for strategy, data in (("spf", spf), ("mst", mst), ("custom", custom)):
        comparison.append({
            "strategy": strategy,
            "label": strategy.upper(),
            "peak_max_util": data["summary"]["peak_max_util"],
            "overcommit_flows": data["summary"]["overcommit_flows"],
            "f1_switch_hops": _flow_hops(data, "F1"),
        })
    knowledge = {
        "title": "CUSTOM 的局限：逐流贪心会制造新的热点",
        "summary": ("CUSTOM 只看下发瞬间的残余带宽，逐流做局部最优；"
                    "不为尚未到达的流预留空间，也不会重路由已建流。"),
        "facts": [
            {"term": "场景", "text": "X 为 2 段短路，Y 为 4 段绕路；全部 10 Mbps。"},
            {"term": "关键步", "text": ("F1 被 CUSTOM 从 X 改到 Y；"
                                        "Y 内部降到 50%，但占用了 F2 的必经链路。")},
            {"term": "陷阱", "text": ("F2 到达时 s4-s5 上已有 F1 的 5 Mbps，"
                                      "叠加 6 Mbps 后 11/10=110%。")},
            {"term": "对比", "text": ("SPF/MST 峰值 90%、0 超卖；CUSTOM 峰值 110%、"
                                      "1 条流超卖，F1 由 2 跳变 4 跳。")},
            {"term": "根因", "text": ("在线贪心 + 不重路由 + 无未来预留，"
                                      "决策顺序会影响结果。")},
        ],
        "comparison": comparison,
        "conclusion": ("不是物理 min-cut 被打满，而是 CUSTOM 自己把 F1 "
                       "移到了 F2 的必经链路上。"),
    }
    return {
        "version": 2,
        "kind": "flow_analysis",
        "id": "custom_greedy_trap",
        "source": "p3_algorithm_simulation",
        "notice": "P3 算法推演 · 非实测",
        "topology_id": "demo_custom_trap",
        "topology_name": "CUSTOM 贪心陷阱 · 6 交换机",
        "topology_signature": topology_signature(spec),
        "spec": spec,
        "algorithm_source": {
            "project": "project3",
            "modules": ["ryu_app/algorithms/residual.py",
                        "ryu_app/algorithms/spf.py",
                        "ryu_app/algorithms/mst.py",
                        "ryu_app/route_service.py"],
            "params": {
                "hop_penalty": p3config.HOP_PENALTY,
                "residual_eps": p3config.RESIDUAL_EPS,
                "overcommit_penalty": p3config.OVERCOMMIT_PENALTY,
                "link_weight": 1.0,
            },
        },
        "strategy_order": list(STRATEGIES),
        "default_strategy": "custom",
        "flows": [{
            "index": i,
            "id": flow["id"],
            "t": flow["t"],
            "src": flow["src"],
            "dst": flow["dst"],
            "demand_mbps": flow["demand_mbps"],
            "label": "%s %s→%s %g Mbps"
                     % (flow["id"], flow["src"], flow["dst"],
                        flow["demand_mbps"]),
        } for i, flow in enumerate(FLOWS)],
        "strategies": strategies,
        "samples": copy.deepcopy(custom["steps"]),
        "bottleneck": custom["summary"]["bottleneck"],
        "duration_s": FLOWS[-1]["t"],
        "sample_interval_s": 2.0,
        "knowledge": knowledge,
        "label": "CUSTOM 贪心陷阱 · 算法推演",
    }


def update_index(payload):
    index = load(INDEX)
    topologies = index.setdefault("topologies", [])
    for topo in topologies:
        if topo.get("id") == "p3_grid4x4":
            topo.setdefault("capabilities", {})["limitation"] = False
            topo.pop("limitation", None)
        if topo.get("id") == "p3_funnel_single_sink":
            topo.setdefault("capabilities", {})["limitation"] = False
            topo.pop("limitation", None)
    entry = next((t for t in topologies
                  if t.get("id") == payload["topology_id"]), None)
    if entry is None:
        entry = {"id": payload["topology_id"]}
        topologies.append(entry)
    entry.update({
        "name": payload["topology_name"],
        "spec": "specs/demo_custom_trap.json",
        "signature": payload["topology_signature"],
        "capabilities": {"algorithm": True, "compare": True,
                         "limitation": True},
        "history": [],
        "demo_only": True,
        "limitation": {
            "file": "limitation/custom_greedy_trap.json",
            "label": payload["label"],
            "source": "p3_simulation",
            "strategy": "custom",
            "kind": "flow_analysis",
        },
        "notes": ("演示拓扑；局限分析/对比均为 P3 算法逐流推演，"
                  "非实测利用率。"),
    })
    index["limitation_default"] = {
        "topology_id": payload["topology_id"],
        "file": "limitation/custom_greedy_trap.json",
    }
    dump(INDEX, index, indent=2)


def main():
    spec = normalize_spec(load(SPEC_PATH))
    p3_modules = _load_p3()
    payload = build_payload(spec, p3_modules)
    dump(BUNDLED_SPEC, spec, indent=2)
    dump(ANALYSIS, payload, indent=2)
    update_index(payload)
    custom = payload["strategies"]["custom"]["summary"]
    print("wrote", ANALYSIS)
    print("CUSTOM peak=%.3f%% overcommit_flows=%s bottleneck=%s" % (
        custom["peak_max_util"], custom["overcommit_flows"],
        custom["bottleneck"]))


if __name__ == "__main__":
    main()
