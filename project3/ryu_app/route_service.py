# -*- coding: utf-8 -*-
"""三种策略的统一路由入口（M2-07 / M2-09）。

控制器只调用 :meth:`RouteService.route`，不关心算法细节；``/api/algo/switch``
改变默认策略后，只影响之后的新调用，已经算出的路径/流表不会被改写。

返回字典（可直接 JSON 序列化）::

    {
      "ok": true, "strategy": "custom",
      "src": "h1", "dst": "h4",
      "path": ["h1", "s1", "s2", "s5", "h4"],
      "switch_path": ["s1", "s2", "s5"],
      "hops": 2, "link_hops": 4,
      "cost": 1.234, "compute_ms": 0.12,
      "overcommit": false, "max_utilization": 0.42
    }

非法策略抛 :class:`RouteError`（400），未知节点抛 404；不可达返回
``ok=false, error="no_path"``，不伪造路径。
"""

from __future__ import annotations

import config
from ryu_app.algorithms import mst as mst_mod
from ryu_app.algorithms import residual, spf
from ryu_app.algorithms.metrics import StrategyMetrics, now_ms
from ryu_app.graph import display_node, normalize_node


class RouteError(Exception):
    def __init__(self, code, message, status=400):
        super(RouteError, self).__init__(message)
        self.code = code
        self.message = message
        self.status = status


def validate_strategy(strategy):
    strategy = str(strategy).strip().lower()
    if strategy not in config.STRATEGIES:
        raise RouteError(
            "invalid_strategy",
            "策略必须是 %s 之一，收到 %r"
            % ("/".join(config.STRATEGIES), strategy), 400)
    return strategy


class RouteService(object):
    def __init__(self, graph, strategy=None, mst_cache=None, metrics=None):
        self.graph = graph
        self.strategy = validate_strategy(
            config.DEFAULT_STRATEGY if strategy is None else strategy)
        self.mst_cache = mst_cache or mst_mod.MSTCache(graph)
        self.metrics = metrics or StrategyMetrics()

    @property
    def available_strategies(self):
        return list(config.STRATEGIES)

    def set_strategy(self, strategy):
        self.strategy = validate_strategy(strategy)
        return self.strategy

    def route(self, src, dst, demand_mbps=0.0, strategy=None):
        chosen = validate_strategy(self.strategy if strategy is None
                                   else strategy)
        src, dst = normalize_node(src), normalize_node(dst)
        if not self.graph.has_node(src):
            raise RouteError("unknown_node", "未知源节点：%s" % display_node(src),
                             404)
        if not self.graph.has_node(dst):
            raise RouteError("unknown_node", "未知目的节点：%s" % display_node(dst),
                             404)
        demand = max(0.0, float(demand_mbps or 0.0))

        started = now_ms()
        if chosen == "spf":
            result = spf.spf_route(self.graph, src, dst)
        elif chosen == "mst":
            result = self.mst_cache.route(src, dst)
        else:
            result = residual.residual_route(
                self.graph, src, dst, demand_mbps=demand)

        # 三种策略用同一口径评估路径的加入后利用率/超卖；否则只有 C 会
        # 报告 overcommit，M7 的横向对比会失真。
        if result.ok:
            max_util, overcommit, _ = residual.evaluate_path(
                self.graph, result.path, demand)
            result.max_utilization = max_util
            result.overcommit = overcommit

        elapsed = now_ms() - started
        result.compute_ms = elapsed
        self.metrics.record(chosen, elapsed)

        payload = result.to_dict()
        payload["demand_mbps"] = demand
        if not result.ok:
            payload["ok"] = False
            payload["error"] = "no_path"
            payload["message"] = "策略 %s 找不到可行路径" % chosen
        return payload

    def stats(self):
        return {
            "strategy": self.strategy,
            "available_strategies": self.available_strategies,
            "metrics": self.metrics.snapshot(),
            "mst_recompute_count": self.mst_cache.recompute_count,
        }


def format_route_log(result, demand_mbps=0.0):
    """统一的流量日志；结果可以是 PathResult 或 route() 返回的 dict。"""
    if hasattr(result, "display_switch_path"):
        src = display_node(result.src)
        dst = display_node(result.dst)
        strategy = result.strategy
        switch_path = result.display_switch_path()
        compute_ms = result.compute_ms
        ok = result.ok
    else:
        src = result.get("src", "?")
        dst = result.get("dst", "?")
        strategy = result.get("strategy", "?")
        switch_path = result.get("switch_path", [])
        compute_ms = result.get("compute_ms", 0.0)
        ok = result.get("ok", False)
    if not ok:
        path_text = "no_path"
    elif switch_path:
        path_text = "->".join(switch_path)
    else:
        path_text = src
    return ("[Traffic] Flow %s->%s (%.1fMbps) routed via [%s] "
            "path: %s, Time: %.2fms"
            % (src, dst, float(demand_mbps), str(strategy).upper(),
               path_text, float(compute_ms)))
