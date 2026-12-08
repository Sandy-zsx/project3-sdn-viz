#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M8 算法复杂度/实时性离线压测（不在 Ryu 事件循环里运行）。

用例
----
- 图族：grid / random；
- 规模：16 / 50 / 100 / 200 节点；
- 密度：sparse / dense（grid 加弦；random 调额外边）；
- 策略：spf / mst / custom。

每个用例在**独立子进程**中运行，父进程负责超时硬杀、CSV/JSON/SVG 汇总。
worker 只输出一行 JSON，避免日志污染。

产物（默认 ``results/``）::

    bench_algorithms.csv
    bench_algorithms.json
    bench_summary.svg
    complexity.json
    complexity.md

用法::

    python3 benchmarks/bench_algorithms.py --quick     # 冒烟
    python3 benchmarks/bench_algorithms.py             # 全量
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import random
import resource
import subprocess
import sys
import time
from datetime import datetime

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config  # noqa: E402
from benchmarks import graph_gen  # noqa: E402
from ryu_app.algorithms import mst as mst_mod  # noqa: E402
from ryu_app.graph import NetworkGraph  # noqa: E402
from ryu_app.route_service import RouteService  # noqa: E402

STRATEGIES = ("spf", "mst", "custom")
SIZES = (16, 50, 100, 200)
KINDS = ("grid", "random")
DENSITIES = ("sparse", "dense")
COLORS = {"spf": "#2563eb", "mst": "#dc2626", "custom": "#16a34a"}


def p95(values):
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(0, int(math.ceil(0.95 * len(ordered))) - 1)]


def p50(values):
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(0, int(math.ceil(0.50 * len(ordered))) - 1)]


def make_case_plan(kind, size, density, seed):
    """生成指定规模/密度的 plan；grid 的 dense 通过加弦实现。"""
    if kind == "grid":
        plan = graph_gen.grid_plan(size)
        if density == "dense":
            switches = list(range(1, size + 1))
            candidates = [
                frozenset((a, b)) for a in switches for b in switches
                if a < b and frozenset((a, b)) not in plan["edges"]
            ]
            rng = random.Random(seed + size)
            rng.shuffle(candidates)
            extra = max(2, size // 2)
            plan["edges"].update(candidates[:extra])
            plan["extra_edges"] = extra
        return plan
    extra = max(2, size // 10) if density == "sparse" else max(4, size)
    return graph_gen.random_plan(size, seed=seed, extra_edges=extra)


def build_network_graph(plan, profile, load_ratio):
    graph = NetworkGraph(
        capacity_mbps=config.get_profile(profile)["link_capacity_mbps"])
    seed = plan.get("seed") or config.SEED
    capacity = config.get_profile(profile)["link_capacity_mbps"]
    for edge in sorted(tuple(sorted(pair)) for pair in plan["edges"]):
        a, b = edge
        graph.add_link(a, b, capacity_mbps=capacity, kind="switch")
        load = graph_gen.deterministic_load_mbps(
            seed, a, b, capacity, max_ratio=load_ratio)
        if load:
            graph.link(a, b).set_measured(a, b, load)
            graph.link(a, b).set_measured(b, a, load)
    for host, switch in plan["host_switches"].items():
        graph.add_link(host, switch, capacity_mbps=capacity, kind="host")
    return graph


def worker(args):
    plan = make_case_plan(args.kind, args.size, args.density, args.seed)
    t0 = time.perf_counter()
    graph = build_network_graph(plan, args.profile, args.load_ratio)
    build_ms = (time.perf_counter() - t0) * 1000.0

    mst_recompute_ms = None
    if args.strategy == "mst":
        t0 = time.perf_counter()
        mst_mod.MSTCache(graph).get()
        mst_recompute_ms = (time.perf_counter() - t0) * 1000.0

    service = RouteService(graph, strategy=args.strategy)
    rng = random.Random(args.seed + args.size)
    hosts = sorted(config.HOST_ADDR)
    pairs = []
    for _ in range(args.repeats + 1):
        src, dst = rng.sample(hosts, 2)
        pairs.append((src, dst))
    # 预热：MST 建树、Dijkstra 导入、缓存等不计入单流 p50/p95。
    warm = service.route(pairs[0][0], pairs[0][1], demand_mbps=2.0)
    times = []
    failures = 0
    for src, dst in pairs[1:]:
        t0 = time.perf_counter()
        result = service.route(src, dst, demand_mbps=2.0)
        times.append((time.perf_counter() - t0) * 1000.0)
        if not result.get("ok"):
            failures += 1

    return {
        "kind": args.kind,
        "size": args.size,
        "density": args.density,
        "strategy": args.strategy,
        "seed": args.seed,
        "n_switch_edges": len(plan["edges"]),
        "n_nodes_total": args.size + len(config.HOST_ADDR),
        "repeats": args.repeats,
        "warm_ok": bool(warm.get("ok")),
        "failures": failures,
        "build_ms": round(build_ms, 3),
        "mst_recompute_ms": (None if mst_recompute_ms is None
                             else round(mst_recompute_ms, 3)),
        "p50_ms": round(p50(times), 5),
        "p95_ms": round(p95(times), 5),
        "max_ms": round(max(times) if times else 0.0, 5),
        "mean_ms": round(sum(times) / len(times) if times else 0.0, 5),
        "rss_kb": int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),
        "error": "",
    }


def run_worker_subprocess(args, row):
    command = [
        sys.executable, os.path.abspath(__file__), "--worker",
        "--kind", args.kind, "--size", str(args.size),
        "--density", args.density, "--strategy", args.strategy,
        "--seed", str(args.seed), "--profile", args.profile,
        "--repeats", str(args.repeats),
        "--load-ratio", str(args.load_ratio),
    ]
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(command, capture_output=True, text=True,
                              timeout=args.timeout)
        if proc.returncode != 0:
            row.update({
                "error": "exit=%d stderr=%s"
                         % (proc.returncode, proc.stderr.strip()[-400:]),
                "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            })
            return row
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        payload["wall_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return payload
    except subprocess.TimeoutExpired:
        row.update({"error": "timeout %.1fs" % args.timeout,
                    "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3)})
        return row
    except (ValueError, OSError) as exc:
        row.update({"error": str(exc),
                    "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3)})
        return row


def write_json(path, payload):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def write_csv(path, rows):
    fields = [
        "kind", "size", "density", "strategy", "n_switch_edges",
        "n_nodes_total", "repeats", "p50_ms", "p95_ms", "max_ms",
        "mean_ms", "build_ms", "mst_recompute_ms", "rss_kb",
        "wall_ms", "failures", "error",
    ]
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields,
                                extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def write_svg(path, rows):
    panels = [(kind, density) for kind in KINDS for density in DENSITIES]
    width, height = 1000, 640
    panel_w, panel_h = 480, 300
    margin_x, margin_y = 30, 30
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d">'
        % (width, height),
        '<rect width="100%" height="100%" fill="#ffffff"/>',
    ]
    for panel_index, (kind, density) in enumerate(panels):
        col = panel_index % 2
        row_index = panel_index // 2
        ox = margin_x + col * (panel_w + 20)
        oy = margin_y + row_index * (panel_h + 30)
        left, top = ox + 55, oy + 35
        plot_w, plot_h = panel_w - 80, panel_h - 75
        subset = [item for item in rows
                  if item.get("kind") == kind
                  and item.get("density") == density
                  and not item.get("error")]
        max_size = max(SIZES)
        max_y = max([1.0] + [float(item.get("p95_ms", 0))
                             for item in subset])
        y_max = max(1.0, math.ceil(max_y * 1.1))
        parts.append('<text x="%d" y="%d" font-size="14" '
                     'font-family="sans-serif">%s / %s (p95 ms)</text>'
                     % (ox, oy + 20, kind, density))
        parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" '
                     'stroke="#111827"/>'
                     % (left, top + plot_h, left + plot_w, top + plot_h))
        parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" '
                     'stroke="#111827"/>'
                     % (left, top, left, top + plot_h))
        for tick in range(0, 5):
            value = y_max * tick / 4.0
            yy = top + plot_h - value / y_max * plot_h
            parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" '
                         'stroke="#e5e7eb"/>'
                         % (left, yy, left + plot_w, yy))
            parts.append('<text x="%d" y="%.1f" font-size="10" '
                         'text-anchor="end" font-family="sans-serif">'
                         '%.2f</text>' % (left - 5, yy + 3, value))
        for strategy in STRATEGIES:
            points = []
            for size in SIZES:
                matches = [item for item in subset
                           if item.get("size") == size
                           and item.get("strategy") == strategy]
                if matches:
                    points.append((size, float(matches[0]["p95_ms"])))
            if not points:
                continue
            coords = " ".join(
                "%.1f,%.1f" % (left + (size - SIZES[0]) /
                               float(max_size - SIZES[0]) * plot_w,
                               top + plot_h - value / y_max * plot_h)
                for size, value in points)
            parts.append('<polyline fill="none" stroke="%s" '
                         'stroke-width="2" points="%s"/>'
                         % (COLORS[strategy], coords))
            for size, value in points:
                xx = left + (size - SIZES[0]) / float(
                    max_size - SIZES[0]) * plot_w
                yy = top + plot_h - value / y_max * plot_h
                parts.append('<circle cx="%.1f" cy="%.1f" r="3" '
                             'fill="%s"/>' % (xx, yy, COLORS[strategy]))
        for size in SIZES:
            xx = left + (size - SIZES[0]) / float(
                max_size - SIZES[0]) * plot_w
            parts.append('<text x="%.1f" y="%d" font-size="10" '
                         'text-anchor="middle" font-family="sans-serif">'
                         '%d</text>' % (xx, top + plot_h + 15, size))
    legend_x = 760
    legend_y = 610
    for index, strategy in enumerate(STRATEGIES):
        yy = legend_y + index * 0
        parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" '
                     'stroke-width="3"/>'
                     % (legend_x + index * 80, yy,
                        legend_x + index * 80 + 20, yy, COLORS[strategy]))
        parts.append('<text x="%d" y="%d" font-size="11" '
                     'font-family="sans-serif">%s</text>'
                     % (legend_x + index * 80 + 24, yy + 4,
                        strategy.upper()))
    parts.append("</svg>")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(parts))


def write_complexity(path_json, path_md, payload):
    write_json(path_json, payload)
    rows = payload["results"]
    lines = [
        "# M8 复杂度/实时性实测汇总",
        "",
        "- 生成时间：%s" % payload["generated_at"],
        "- profile：%s；repeats=%d；baseline load=%.0f%%"
        % (payload["profile"], payload["repeats"],
           payload["load_ratio"] * 100),
        "",
        "| 图族 | 密度 | 交换机 | 策略 | p50(ms) | p95(ms) | max(ms) | "
        "MST 重算(ms) | RSS(KB) |",
        "|---|---|---:|---|---:|---:|---:|---:|---:|",
    ]
    for item in rows:
        if item.get("error"):
            lines.append("| %s | %s | %s | %s | ERROR: %s | | | | |"
                         % (item.get("kind"), item.get("density"),
                            item.get("size"), item.get("strategy"),
                            item["error"]))
            continue
        lines.append(
            "| %s | %s | %d | %s | %.3f | %.3f | %.3f | %s | %d |"
            % (item["kind"], item["density"], item["size"],
               item["strategy"], item["p50_ms"], item["p95_ms"],
               item["max_ms"],
               "-" if item.get("mst_recompute_ms") is None
               else "%.3f" % item["mst_recompute_ms"],
               item["rss_kb"]))
    lines.extend(["", "## 100 节点", ""])
    hundred = [item for item in rows
               if item.get("size") == 100 and not item.get("error")]
    if hundred:
        worst = max(hundred, key=lambda item: item["p95_ms"])
        lines.append("- 100 节点最差 p95：%s / %s / %s = **%.3f ms**。"
                     % (worst["kind"], worst["density"],
                        worst["strategy"], worst["p95_ms"]))
        over = [item for item in hundred if item["p95_ms"] > 50.0]
        lines.append("- 超过 50ms 的 100 节点用例：%d 个。" % len(over))
        if over:
            lines.append("  - " + "; ".join(
                "%s/%s/%s=%.1fms" % (item["kind"], item["density"],
                                     item["strategy"], item["p95_ms"])
                for item in over))
    else:
        lines.append("- 没有完成的 100 节点用例。")
    lines.extend([
        "",
        "> 数据来自子进程隔离的真实 `RouteService.route` 调用；",
        "> 图表见 `results/bench_summary.svg`。",
        "",
    ])
    with open(path_md, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def _main(argv=None):
    parser = argparse.ArgumentParser(description="M8 算法复杂度离线压测")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--kind", default="grid", choices=KINDS)
    parser.add_argument("--size", type=int, default=16)
    parser.add_argument("--density", default="sparse", choices=DENSITIES)
    parser.add_argument("--strategy", default="spf", choices=STRATEGIES)
    parser.add_argument("--seed", type=int, default=config.SEED)
    parser.add_argument("--profile", default=config.DEFAULT_PROFILE,
                        choices=list(config.PROFILE_NAMES))
    parser.add_argument("--repeats", type=int, default=100)
    parser.add_argument("--load-ratio", type=float, default=0.3)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--outdir", default=config.RESULTS_DIR)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--json-only", action="store_true",
                        help="worker 模式用")
    args = parser.parse_args(argv)

    if args.worker:
        try:
            payload = worker(args)
        except Exception as exc:                             # noqa: BLE001
            payload = {
                "kind": args.kind, "size": args.size,
                "density": args.density, "strategy": args.strategy,
                "seed": args.seed, "error": "%s: %s"
                                           % (type(exc).__name__, exc),
            }
        print(json.dumps(payload, ensure_ascii=False))
        return 0 if not payload.get("error") else 1

    if args.quick:
        sizes = (16, 50)
        repeats = min(args.repeats, 10)
    else:
        sizes = SIZES
        repeats = args.repeats
    os.makedirs(args.outdir, exist_ok=True)
    cases = [(kind, size, density, strategy)
             for kind in KINDS for size in sizes
             for density in DENSITIES for strategy in STRATEGIES]
    results = []
    started = time.time()
    for index, (kind, size, density, strategy) in enumerate(cases, 1):
        template = {
            "kind": kind, "size": size, "density": density,
            "strategy": strategy, "seed": args.seed,
            "n_switch_edges": None, "n_nodes_total": size + 4,
            "repeats": repeats, "p50_ms": 0.0, "p95_ms": 0.0,
            "max_ms": 0.0, "mean_ms": 0.0, "build_ms": 0.0,
            "mst_recompute_ms": None, "rss_kb": 0, "wall_ms": 0.0,
            "failures": 0, "error": "",
        }
        args.kind, args.size = kind, size
        args.density, args.strategy = density, strategy
        args.repeats = repeats
        row = run_worker_subprocess(args, template)
        results.append(row)
        print("[%d/%d] %s/%s/%d/%s p95=%s%s"
              % (index, len(cases), kind, density, size, strategy,
                 row.get("p95_ms"), " ERROR" if row.get("error") else ""))

    payload = {
        "ok": any(not item.get("error") for item in results),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "profile": args.profile,
        "seed": args.seed,
        "repeats": repeats,
        "load_ratio": args.load_ratio,
        "sizes": list(sizes),
        "kinds": list(KINDS),
        "densities": list(DENSITIES),
        "strategies": list(STRATEGIES),
        "elapsed_s": round(time.time() - started, 3),
        "python": sys.version.split()[0],
        "results": results,
    }
    stem = os.path.join(args.outdir, "bench_algorithms")
    write_json(stem + ".json", payload)
    write_csv(stem + ".csv", results)
    write_svg(os.path.join(args.outdir, "bench_summary.svg"), results)
    write_complexity(os.path.join(args.outdir, "complexity.json"),
                     os.path.join(args.outdir, "complexity.md"), payload)
    print("json: %s.json" % stem)
    print("csv: %s.csv" % stem)
    print("svg: %s/bench_summary.svg" % args.outdir)
    print("complexity: %s/complexity.{json,md}" % args.outdir)
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    sys.exit(_main())
