# -*- coding: utf-8 -*-
"""策略 A：SPF / Dijkstra 最短路（M2-02）。

复杂度 O((V+E) log V)（二叉堆），单次单流决策；不感知负载，只使用链路
静态权重（默认每跳 1.0）。因此流量会自然堆到最短路径上，这是后续与
策略 C 对比的基线。

正确性：非负权重下 Dijkstra 的贪心选择成立；实现用 ``(dist, node_key)``
入堆，并在等距时选择排序键更小的前驱，保证同一张图、同一 seed 下结果
可复现（不会因 set/dict 遍历顺序不同而漂移）。
"""

from __future__ import annotations

import heapq
import math

from ryu_app.algorithms.metrics import now_ms
from ryu_app.algorithms.result import PathResult
from ryu_app.graph import normalize_node, node_sort_key


def default_weight(graph, u, v, link):
    return link.weight


def dijkstra(graph, src, dst=None, weight_fn=None):
    """返回 ``(dist, prev)``；不可达节点不在 dist 中。

    ``weight_fn(graph, u, v, link) -> float``；负数或非有限权重视为不可用
    边（Dijkstra 不能处理负权）。
    """
    src = normalize_node(src)
    dst = None if dst is None else normalize_node(dst)
    weight_fn = weight_fn or default_weight

    dist = {src: 0.0}
    prev = {}
    heap = [(0.0, node_sort_key(src), src)]

    while heap:
        current_dist, _, u = heapq.heappop(heap)
        if current_dist != dist.get(u):
            continue
        if dst is not None and u == dst:
            break
        for v in graph.neighbors(u):
            link = graph.link(u, v)
            try:
                weight = float(weight_fn(graph, u, v, link))
            except (TypeError, ValueError, ZeroDivisionError):
                continue
            if not math.isfinite(weight) or weight < 0:
                continue
            candidate = current_dist + weight
            old = dist.get(v)
            if old is None or candidate < old - 1e-12:
                dist[v] = candidate
                prev[v] = u
                heapq.heappush(heap, (candidate, node_sort_key(v), v))
            elif abs(candidate - old) <= 1e-12:
                # 等距时用更小的前驱排序键，保证确定性。
                old_prev = prev.get(v)
                if old_prev is None or node_sort_key(u) < node_sort_key(old_prev):
                    prev[v] = u

    return dist, prev


def reconstruct_path(prev, src, dst):
    src, dst = normalize_node(src), normalize_node(dst)
    if src == dst:
        return [src]
    if dst not in prev:
        return None
    path = [dst]
    seen = {dst}
    node = dst
    while node != src:
        node = prev.get(node)
        if node is None or node in seen:
            return None
        path.append(node)
        seen.add(node)
    path.reverse()
    return path


def spf_route(graph, src, dst, weight_fn=None):
    """策略 A 的单流路径。"""
    src, dst = normalize_node(src), normalize_node(dst)
    started = now_ms()
    dist, prev = dijkstra(graph, src, dst, weight_fn=weight_fn)
    elapsed = now_ms() - started
    path = reconstruct_path(prev, src, dst)
    if path is None:
        return PathResult(strategy="spf", src=src, dst=dst,
                          compute_ms=elapsed, reason="no_path")
    return PathResult(strategy="spf", src=src, dst=dst,
                      path=path, cost=dist.get(dst, 0.0),
                      compute_ms=elapsed)
