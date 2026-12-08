#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M2 直观验收：同一组合成负载下，A/B/C 三种策略的路径与利用率对比。

**重要**：这是离线算法演示，负载是人工合成并写入 ``reserved_mbps`` 的，
不是 iperf 实测数据。它只用于证明算法行为/差异；报告里的性能结论必须
引用 M7（同一 trace 回放）和 M8（16/50/100/200 节点压测）的真实结果。

用法::

    python3 scripts/demo_m2.py
    python3 scripts/demo_m2.py --json-out results/m2_demo.json
    python3 scripts/demo_m2.py 2>&1 | tee results/logs/M2/demo.txt
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config  # noqa: E402
from ryu_app.algorithms.residual import evaluate_path  # noqa: E402
from ryu_app.graph import (NetworkGraph, display_node,  # noqa: E402
                           normalize_node)
from ryu_app.route_service import RouteService  # noqa: E402

ROWS, COLS = config.GRID_ROWS, config.GRID_COLS

# 固定流序列：同一份序列回放三次，保证 A/B/C 可比。
FLOWS = [
    ("h1", "h4", 4.0),
    ("h2", "h3", 4.0),
    ("h1", "h4", 3.0),
    ("h2", "h3", 3.0),
    ("h1", "h3", 2.0),
    ("h2", "h4", 2.0),
    ("h1", "h2", 2.0),
    ("h3", "h4", 2.0),
]


def switch_id(row, col):
    return row * COLS + col + 1


def build_graph(profile="small"):
    graph = NetworkGraph(
        capacity_mbps=config.get_profile(profile)["link_capacity_mbps"])
    for r in range(ROWS):
        for c in range(COLS):
            node = switch_id(r, c)
            graph.add_node(node)
            if c + 1 < COLS:
                graph.add_link(node, switch_id(r, c + 1))
            if r + 1 < ROWS:
                graph.add_link(node, switch_id(r + 1, c))
    for host, (row, col) in config.HOST_POS.items():
        graph.add_link(host, switch_id(row, col), kind="host")
    return graph


def utilization_values(graph, kind):
    values = []
    for u, v, link in graph.directed_edges():
        if link.kind == kind:
            values.append(link.utilization(u, v))
    return values


def top_links(graph, limit=6):
    rows = []
    for u, v, link in graph.directed_edges():
        util = link.utilization(u, v)
        if util <= 0:
            continue
        rows.append({
            "src": display_node(u),
            "dst": display_node(v),
            "kind": link.kind,
            "utilization": util,
            "effective_mbps": link.effective_mbps(u, v),
            "capacity_mbps": link.capacity_mbps,
        })
    rows.sort(key=lambda item: item["utilization"], reverse=True)
    return rows[:limit]


def run_strategy(strategy, profile="small"):
    graph = build_graph(profile)
    service = RouteService(graph, strategy=strategy)
    flow_rows = []
    rejected = 0
    overcommit_flows = 0
    total_hops = 0
    total_ms = 0.0

    for index, (src, dst, demand) in enumerate(FLOWS, 1):
        result = service.route(src, dst, demand_mbps=demand,
                               strategy=strategy)
        if not result["ok"]:
            rejected += 1
            flow_rows.append({
                "index": index, "src": src, "dst": dst,
                "demand_mbps": demand, "ok": False,
                "reason": result.get("error", "no_path"),
            })
            continue

        raw_path = [normalize_node(node) for node in result["path"]]
        max_util, overcommit, _ = evaluate_path(graph, raw_path, demand)
        for u, v in zip(raw_path, raw_path[1:]):
            graph.add_reserved(u, v, demand)

        total_hops += result["hops"]
        total_ms += result["compute_ms"]
        if overcommit:
            overcommit_flows += 1
        flow_rows.append({
            "index": index,
            "src": src,
            "dst": dst,
            "demand_mbps": demand,
            "ok": True,
            "path": result["path"],
            "switch_path": result["switch_path"],
            "hops": result["hops"],
            "cost": result["cost"],
            "compute_ms": result["compute_ms"],
            "max_utilization_after": max_util,
            "overcommit": overcommit,
        })

    switch_utils = utilization_values(graph, "switch")
    host_utils = utilization_values(graph, "host")
    summary = {
        "flows": len(FLOWS),
        "routed": len(FLOWS) - rejected,
        "rejected": rejected,
        "max_switch_utilization": max(switch_utils) if switch_utils else 0.0,
        "avg_switch_utilization": (
            sum(switch_utils) / len(switch_utils) if switch_utils else 0.0),
        "max_host_utilization": max(host_utils) if host_utils else 0.0,
        "total_switch_hops": total_hops,
        "avg_switch_hops": (total_hops / (len(FLOWS) - rejected)
                            if len(FLOWS) > rejected else 0.0),
        "overcommit_flows": overcommit_flows,
        "total_compute_ms": total_ms,
    }
    return graph, flow_rows, summary, top_links(graph)


def fmt_path(path):
    return "->".join(path) if path else "-"


def print_strategy(strategy, flow_rows, summary):
    print("\n--- 策略 %s ---" % strategy.upper())
    for row in flow_rows:
        if not row["ok"]:
            print("flow %d %s->%s %.1fMbps  REJECTED (%s)"
                  % (row["index"], row["src"], row["dst"],
                     row["demand_mbps"], row["reason"]))
            continue
        print("flow %d %s->%s %.1fMbps  path=%s  hops=%d  "
              "max_util=%.1f%%  overcommit=%s  %.3fms"
              % (row["index"], row["src"], row["dst"],
                 row["demand_mbps"], fmt_path(row["path"]), row["hops"],
                 row["max_utilization_after"] * 100.0,
                 "yes" if row["overcommit"] else "no",
                 row["compute_ms"]))
    print("汇总：switch_max=%.1f%%  switch_avg=%.1f%%  host_max=%.1f%%  "
          "总跳数=%d  平均跳数=%.2f  超卖流=%d  总耗时=%.3fms"
          % (summary["max_switch_utilization"] * 100.0,
             summary["avg_switch_utilization"] * 100.0,
             summary["max_host_utilization"] * 100.0,
             summary["total_switch_hops"], summary["avg_switch_hops"],
             summary["overcommit_flows"], summary["total_compute_ms"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description="M2 三策略离线对比演示")
    parser.add_argument("--profile", default=config.DEFAULT_PROFILE,
                        choices=list(config.PROFILE_NAMES))
    parser.add_argument("--json-out", default=None,
                        help="把完整结果写入 JSON（供报告/PPT 引用）")
    args = parser.parse_args(argv)

    capacity = config.get_profile(args.profile)["link_capacity_mbps"]
    print("=== M2 三种策略离线对比（合成负载，不是 iperf 实测） ===")
    print("profile=%s  capacity=%.1f Mbps  switches=16  links=24  hosts=4"
          % (args.profile, capacity))
    print("固定流序列（同一序列回放三次）：")
    for index, (src, dst, demand) in enumerate(FLOWS, 1):
        print("  flow %d: %s -> %s  %.1f Mbps" % (index, src, dst, demand))

    payload = {
        "note": "离线合成负载演示，不是 iperf 实测；性能结论以 M7/M8 为准",
        "generated_at": datetime.datetime.now().astimezone().isoformat(),
        "profile": args.profile,
        "capacity_mbps": capacity,
        "flows": [{"src": s, "dst": d, "demand_mbps": m}
                  for s, d, m in FLOWS],
        "strategies": {},
    }

    for strategy in config.STRATEGIES:
        _graph, flow_rows, summary, links = run_strategy(strategy,
                                                         args.profile)
        print_strategy(strategy, flow_rows, summary)
        print("利用率最高的链路（方向）：")
        for link in links:
            print("  %s->%s [%s] %.1f%% (%.1f/%.1f Mbps)"
                  % (link["src"], link["dst"], link["kind"],
                     link["utilization"] * 100.0,
                     link["effective_mbps"], link["capacity_mbps"]))
        payload["strategies"][strategy] = {
            "flows": flow_rows,
            "summary": summary,
            "top_links": links,
        }

    print("\n=== 对比汇总 ===")
    print("%-8s %12s %12s %10s %10s %12s"
          % ("策略", "switch_max", "switch_avg", "总跳数", "超卖流", "总耗时(ms)"))
    for strategy in config.STRATEGIES:
        summary = payload["strategies"][strategy]["summary"]
        print("%-8s %11.1f%% %11.1f%% %10d %10d %12.3f"
              % (strategy.upper(),
                 summary["max_switch_utilization"] * 100.0,
                 summary["avg_switch_utilization"] * 100.0,
                 summary["total_switch_hops"],
                 summary["overcommit_flows"],
                 summary["total_compute_ms"]))
    print("\n注意：本演示的负载是人工写入 reserved_mbps 的合成值；"
          "真实结论请看 M7/M8。")

    if args.json_out:
        path = os.path.abspath(args.json_out)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2,
                      sort_keys=True)
        print("JSON 已写入：%s" % path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
