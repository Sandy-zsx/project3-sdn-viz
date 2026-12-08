#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Project 3 可扩展拓扑/图生成器（纯标准库，不依赖 Mininet / Ryu）。

来源：复制 Project 2 的 ``graph_gen.py`` 后裁剪，保留 grid/random 两种图族与
确定性随机数调用顺序；新增**确定性链路容量/基线负载**，供策略 C 的离线对比
实验使用。输出改为合法 JSON，便于 ``sha256sum`` 验证可复现性。

两种图族
--------
grid
    规整网格，规模可控：16 → 4×4，50 → 5×10，100 → 10×10，200 → 10×20；
    h1..h4 挂四角。
random
    随机生成树 + 额外边，平均度约 3；同一 seed 的随机调用顺序固定。

用法::

    python3 benchmarks/graph_gen.py --dump --kind grid --switches 16
    python3 benchmarks/graph_gen.py --dump --kind random --switches 16 --seed 20261114
    python3 benchmarks/graph_gen.py --describe --kind grid --switches 16
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config  # noqa: E402

HOST_ADDR = dict(config.HOST_ADDR)
HOST_NAMES = sorted(HOST_ADDR)
N_HOSTS = len(HOST_NAMES)
DEFAULT_SEED = config.SEED


# ------------------------------------------------------------------ 网格
def _grid_shape(n_switches):
    """把 n 拆成尽量接近正方形的 (rows, cols)，rows <= cols。"""
    n = int(n_switches)
    if n < 4:
        raise ValueError("网格至少需要 4 台交换机，收到 %d" % n)
    rows = 1
    for candidate in range(1, int(n ** 0.5) + 1):
        if n % candidate == 0:
            rows = candidate
    return rows, n // rows


def _sw_id(row, col, cols):
    """行优先编号：s(i,j) -> i*cols + j + 1。"""
    return row * cols + col + 1


def grid_plan(n_switches):
    """规整网格 plan；四角挂 h1..h4。"""
    rows, cols = _grid_shape(n_switches)
    n = rows * cols
    edges = set()
    for r in range(rows):
        for c in range(cols):
            if c + 1 < cols:                       # 水平
                edges.add(frozenset((_sw_id(r, c, cols),
                                     _sw_id(r, c + 1, cols))))
            if r + 1 < rows:                       # 垂直
                edges.add(frozenset((_sw_id(r, c, cols),
                                     _sw_id(r + 1, c, cols))))

    host_switches = {
        "h1": _sw_id(0, 0, cols),                  # 左上
        "h2": _sw_id(0, cols - 1, cols),           # 右上
        "h3": _sw_id(rows - 1, 0, cols),           # 左下
        "h4": _sw_id(rows - 1, cols - 1, cols),    # 右下
    }
    return {
        "kind": "grid",
        "n_switches": n,
        "rows": rows,
        "cols": cols,
        "edges": edges,
        "host_switches": host_switches,
        "seed": None,
        "extra_edges": 0,
        "spread_ok": True,
    }


# ------------------------------------------------------------------ 随机图
def resolve_seed(seed=None):
    """显式参数 > TOPO_SEED > DEFAULT_SEED；支持 'random' / 'none' / '0'。"""
    if seed is not None:
        if isinstance(seed, str) and seed.lower() in ("random", "none", "0"):
            return random.SystemRandom().randrange(1, 2 ** 31)
        return int(seed)
    raw = os.environ.get("TOPO_SEED", "").strip()
    if not raw or raw.lower() == "default":
        return DEFAULT_SEED
    if raw.lower() in ("random", "none", "0"):
        return random.SystemRandom().randrange(1, 2 ** 31)
    return int(raw)


def resolve_extra_edges(value=None, n_switches=50):
    """默认额外边 = max(4, n//2)，让平均度稳定在约 3。"""
    if value is not None:
        return max(0, int(value))
    raw = os.environ.get("TOPO_EXTRA_EDGES", "").strip()
    if raw:
        return max(0, int(raw))
    return max(4, int(n_switches) // 2)


def _degree_spread_ok(degrees):
    """度数不能全部相同：至少 3 种取值，且最大最小差 >= 2。"""
    values = list(degrees.values())
    return len(set(values)) >= 3 and (max(values) - min(values)) >= 2


def random_plan(n_switches, seed=None, extra_edges=None, max_attempts=50):
    """随机连通图 plan：递归生成树 + 随机额外边（同 seed 完全可复现）。"""
    n = int(n_switches)
    if n < 4:
        raise ValueError("随机图至少需要 4 台交换机，收到 %d" % n)
    base_seed = resolve_seed(seed)
    extra = resolve_extra_edges(extra_edges, n)
    switches = list(range(1, n + 1))

    last = None
    for attempt in range(max(1, int(max_attempts))):
        actual_seed = base_seed + attempt
        rng = random.Random(actual_seed)

        # 1) 随机生成树：每个新节点连到一个编号更小的节点，必然连通
        edges = set()
        for i in range(1, n):
            parent = rng.randrange(i)
            edges.add(frozenset((switches[i], switches[parent])))

        # 2) 从所有未连接的交换机对里随机抽 extra 条
        candidates = [frozenset((a, b))
                      for a in switches for b in switches
                      if a < b and frozenset((a, b)) not in edges]
        rng.shuffle(candidates)
        for edge in candidates[:extra]:
            edges.add(edge)

        degrees = {s: 0 for s in switches}
        for edge in edges:
            for s in edge:
                degrees[s] += 1
        spread_ok = _degree_spread_ok(degrees)

        # 3) 4 台主机挂到 4 台不同的交换机
        host_switches = dict(zip(HOST_NAMES, rng.sample(switches, N_HOSTS)))

        last = {
            "kind": "random",
            "n_switches": n,
            "rows": None,
            "cols": None,
            "edges": edges,
            "host_switches": host_switches,
            "seed": actual_seed,
            "extra_edges": len(edges) - (n - 1),
            "spread_ok": spread_ok,
        }
        if spread_ok:
            return last

    return last


# ------------------------------------------------------------------ 通用
def make_plan(kind, n_switches, seed=None, extra_edges=None):
    kind = str(kind).lower()
    if kind == "grid":
        return grid_plan(n_switches)
    if kind == "random":
        return random_plan(n_switches, seed=seed, extra_edges=extra_edges)
    raise ValueError("kind 只支持 'grid' 或 'random'，收到 %r" % kind)


def build_graph(plan):
    """plan -> {dpid: set(neighbor)}；与控制器 self.graph 的表示一致。"""
    graph = {i: set() for i in range(1, plan["n_switches"] + 1)}
    for edge in plan["edges"]:
        a, b = tuple(edge)
        graph[a].add(b)
        graph[b].add(a)
    return graph


def graph_stats(plan):
    graph = build_graph(plan)
    degrees = {node: len(nbrs) for node, nbrs in graph.items()}
    hist = {}
    for degree in degrees.values():
        hist[degree] = hist.get(degree, 0) + 1
    n_edges = len(plan["edges"])
    n_nodes = plan["n_switches"]
    return {
        "n_switches": n_nodes,
        "n_hosts": N_HOSTS,
        "n_nodes_total": n_nodes + N_HOSTS,
        "n_edges": n_edges,
        "n_cycles": n_edges - n_nodes + 1,
        "avg_degree": (2.0 * n_edges / n_nodes) if n_nodes else 0.0,
        "degrees": degrees,
        "degree_hist": hist,
        "degree_min": min(degrees.values()) if degrees else 0,
        "degree_max": max(degrees.values()) if degrees else 0,
        "connected": (len(_bfs_nodes(graph, 1)) == n_nodes),
    }


def _bfs_nodes(graph, start):
    seen = {start}
    queue = [start]
    while queue:
        node = queue.pop()
        for nbr in graph.get(node, ()):
            if nbr not in seen:
                seen.add(nbr)
                queue.append(nbr)
    return seen


# ------------------------------------------------------------------ 链路容量 / 负载
def _unit_interval(seed, a, b):
    """稳定的 [0, 1) 伪随机数；不使用 Python 内置 hash（受 PYTHONHASHSEED 影响）。"""
    text = "%s|%s|%s" % (seed, a, b)
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / float(1 << 64)


def deterministic_load_mbps(seed, a, b, capacity_mbps, max_ratio=0.0):
    """确定性基线负载（Mbps）。

    ``max_ratio=0`` 表示空载；否则在 ``[0, max_ratio * capacity]`` 内按
    ``sha256(seed|a|b)`` 取值。同一 seed/端点/容量永远得到同一个数，
    方便策略 C 的离线对比复现。方向无关（先规范化端点）。
    """
    if max_ratio <= 0:
        return 0.0
    lo, hi = min(a, b), max(a, b)
    unit = _unit_interval(seed, lo, hi)
    return round(float(capacity_mbps) * float(max_ratio) * unit, 6)


def _edge_pairs(plan):
    return sorted(tuple(sorted(edge)) for edge in plan["edges"])


def plan_links(plan, profile=None, load_ratio=0.0):
    """返回按端点排序的链路列表，含容量与确定性基线负载。"""
    prof = config.get_profile(profile)
    capacity = prof["link_capacity_mbps"]
    seed = plan.get("seed")
    if seed is None:
        seed = DEFAULT_SEED
    links = []
    for a, b in _edge_pairs(plan):
        links.append({
            "a": a,
            "b": b,
            "capacity_mbps": capacity,
            "baseline_load_mbps": deterministic_load_mbps(
                seed, a, b, capacity, max_ratio=load_ratio),
        })
    return links


def plan_to_dict(plan, profile=None, load_ratio=0.0):
    """plan -> 全部字段可 JSON 序列化的字典（输出稳定，可做 sha256 比对）。"""
    prof = config.get_profile(profile)
    stats = graph_stats(plan)
    return {
        "kind": plan["kind"],
        "profile": prof["name"],
        "n_switches": plan["n_switches"],
        "rows": plan["rows"],
        "cols": plan["cols"],
        "seed": plan["seed"],
        "extra_edges": plan["extra_edges"],
        "spread_ok": plan["spread_ok"],
        "edges": [list(pair) for pair in _edge_pairs(plan)],
        "host_switches": dict(plan["host_switches"]),
        "host_addr": {host: {"ip": ip, "mac": mac}
                      for host, (ip, mac) in HOST_ADDR.items()},
        "links": plan_links(plan, profile=prof["name"], load_ratio=load_ratio),
        "stats": stats,
    }


def describe(plan):
    """人读摘要（不用于 sha256 比对）。"""
    stats = graph_stats(plan)
    hist = stats["degree_hist"]
    lines = []
    if plan["kind"] == "grid":
        lines.append("图族：grid（%d 行 × %d 列）" % (plan["rows"], plan["cols"]))
    else:
        lines.append("图族：random（种子 %d，额外边 %d 条）"
                     % (plan["seed"], plan["extra_edges"]))
        if not plan.get("spread_ok", True):
            lines.append("警告：50 次尝试内未满足度数分散约束，已接受最后一个 plan")
    lines.extend([
        "节点数：%d 台交换机 + %d 台主机 = %d"
        % (stats["n_switches"], stats["n_hosts"], stats["n_nodes_total"]),
        "交换机间链路：%d 条" % stats["n_edges"],
        "平均度：%.3f（范围 %d .. %d）"
        % (stats["avg_degree"], stats["degree_min"], stats["degree_max"]),
        "独立环数 E-V+1 = %d - %d + 1 = %d"
        % (stats["n_edges"], stats["n_switches"], stats["n_cycles"]),
        "度数分布：%s"
        % "，".join("度%d: %d 台" % (d, hist[d]) for d in sorted(hist)),
        "连通性：%s" % ("连通 OK" if stats["connected"] else "不连通 FAIL"),
    ])
    for host in HOST_NAMES:
        lines.append("  %s -> s%d" % (host, plan["host_switches"][host]))
    return "\n".join(lines)


# ------------------------------------------------------------------ CLI
def _main(argv=None):
    parser = argparse.ArgumentParser(description="Project 3 可扩展图生成器")
    parser.add_argument("--dump", action="store_true",
                        help="输出 JSON（稳定排序，可用 sha256 验证可复现性）")
    parser.add_argument("--describe", action="store_true",
                        help="输出人读摘要")
    parser.add_argument("--kind", choices=["grid", "random"], default="grid")
    parser.add_argument("--switches", type=int, default=50,
                        help="交换机数量（默认 50）")
    parser.add_argument("--seed", default=None,
                        help="随机种子；也可用 TOPO_SEED，填 random 表示随机")
    parser.add_argument("--extra-edges", type=int, default=None,
                        help="随机图在生成树之外额外加的边数")
    parser.add_argument("--profile", default=config.DEFAULT_PROFILE,
                        choices=list(config.PROFILE_NAMES),
                        help="链路容量取自哪套 profile")
    parser.add_argument("--load-ratio", type=float, default=0.0,
                        help="基线负载上限占容量比例（0 表示空载）")
    args = parser.parse_args(argv)

    plan = make_plan(args.kind, args.switches, seed=args.seed,
                     extra_edges=args.extra_edges)
    if args.dump:
        data = plan_to_dict(plan, profile=args.profile,
                            load_ratio=args.load_ratio)
        print(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False))
        return 0
    if args.describe:
        print("=== 概要 ===")
        print(describe(plan))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(_main())
