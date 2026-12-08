# -*- coding: utf-8 -*-
"""策略 C：剩余带宽加权 Dijkstra（M2-06）。

对方向边 ``u -> v``：

.. math::

    L_e &= \\max(measured_e, reserved_e) \\\\
    u_e &= (L_e + d) / C_e \\\\
    \\rho_e &= 1 - u_e \\\\
    cost(e) &=
        \\begin{cases}
        1 / \\max(\\rho_e, EPS) + \\beta, & \\rho_e > 0 \\\\
        OVERCOMMIT\\_PENALTY, & \\rho_e \\le 0
        \\end{cases}

设计理由：Min-Max 目标要压低全网最高链路利用率。``1/ρ`` 是凸惩罚，ρ 越小
代价增长越快，新流会被推离接近饱和的边；``β`` 抑制“为了 1% 空闲绕 10 跳”。
饱和边不给无穷大，而是给有限惩罚，保证图仍可路由，同时把
``overcommit=True`` 暴露给报告/实验（允许超卖，不能悄悄截断）。

局限：这是在线贪心，不是全局最优；已建流不重路由，决策顺序会影响结果，
可能换来更长的平均路径。复杂度与 SPF 相同 O((V+E) log V)，单次决策
毫秒级；大拓扑的实测与降级方案在 M8 给出。
"""

from __future__ import annotations

import config
from ryu_app.algorithms.metrics import now_ms
from ryu_app.algorithms.result import PathResult
from ryu_app.algorithms.spf import dijkstra, reconstruct_path
from ryu_app.graph import normalize_node


def edge_cost(link, src, dst, demand_mbps=0.0,
              beta=None, eps=None, overcommit_penalty=None):
    """策略 C 的单向边代价；返回值有限，饱和边也允许继续走。"""
    beta = config.HOP_PENALTY if beta is None else float(beta)
    eps = config.RESIDUAL_EPS if eps is None else float(eps)
    overcommit_penalty = (config.OVERCOMMIT_PENALTY
                          if overcommit_penalty is None
                          else float(overcommit_penalty))
    demand = max(0.0, float(demand_mbps))
    load = link.effective_mbps(src, dst) + demand
    utilization = load / link.capacity_mbps
    residual = 1.0 - utilization
    if residual <= 0:
        return overcommit_penalty
    return 1.0 / max(residual, eps) + beta


def evaluate_path(graph, path, demand_mbps=0.0):
    """返回路径加入新流后的 ``(max_utilization, overcommit, cost)``。"""
    demand = max(0.0, float(demand_mbps))
    max_util = 0.0
    overcommit = False
    total_cost = 0.0
    for u, v in zip(path, path[1:]):
        link = graph.link(u, v)
        if link is None:
            return float("inf"), True, float("inf")
        load = link.effective_mbps(u, v) + demand
        utilization = load / link.capacity_mbps
        max_util = max(max_util, utilization)
        if load > link.capacity_mbps + 1e-12:
            overcommit = True
        total_cost += edge_cost(link, u, v, demand)
    return max_util, overcommit, total_cost


def residual_route(graph, src, dst, demand_mbps=0.0,
                   beta=None, eps=None, overcommit_penalty=None):
    """策略 C 的单流路径。"""
    src, dst = normalize_node(src), normalize_node(dst)
    started = now_ms()

    def weight_fn(_graph, u, v, link):
        return edge_cost(link, u, v, demand_mbps,
                         beta=beta, eps=eps,
                         overcommit_penalty=overcommit_penalty)

    dist, prev = dijkstra(graph, src, dst, weight_fn=weight_fn)
    elapsed = now_ms() - started
    path = reconstruct_path(prev, src, dst)
    if path is None:
        return PathResult(strategy="custom", src=src, dst=dst,
                          compute_ms=elapsed, reason="no_path")

    max_util, overcommit, _ = evaluate_path(graph, path, demand_mbps)
    return PathResult(
        strategy="custom", src=src, dst=dst, path=path,
        cost=dist.get(dst, 0.0), compute_ms=elapsed,
        overcommit=overcommit, max_utilization=max_util)
