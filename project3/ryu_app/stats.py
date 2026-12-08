# -*- coding: utf-8 -*-
"""端口统计、差分速率、EWMA 与历史环（M5-01 ~ M5-06）。

数据来源
--------
控制器每 ``STATS_INTERVAL_S`` 向每台交换机发 ``OFPPortStatsRequest``，
回复走 ``EventOFPPortStatsReply`` 异步处理。**不使用** ``get_all_*`` /
``ofctl_rest`` 的阻塞接口，否则会和 Ryu 的事件循环互等。

累计值 → 速率
-------------
端口统计是累计字节。第一次看到某端口只建基线（速率 0）；之后::

    rate_bps = max(0, Δbytes * 8) / Δt
    ewma     = ALPHA * rate_bps + (1 - ALPHA) * previous_ewma

EWMA 从 0 起步，避免首轮尖峰。停流后 Δbytes=0，EWMA 会按 α 衰减，
最终回到 0；这是“曲线必须回落”的数据基础。

端口 → 链路
-----------
交换机间链路：``u -> v`` 的速率是 u 侧端口的 ``tx_bps``；
主机接入链路：``switch -> host`` 是交换机端口的 ``tx_bps``，
``host -> switch`` 是同一端口的 ``rx_bps``。主机链路也进入 max/avg，
否则 h4 的单出口瓶颈永远看不到。

本模块只做纯内存计算，不 import Ryu，单测可直接注入假时钟与假回复。
"""

from __future__ import annotations

import logging
import time
from collections import deque
from datetime import datetime

import config


def _iso_time(ts):
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds")


class PortStatsCollector(object):
    """维护端口累计值基线、EWMA 速率、链路利用率与历史。"""

    def __init__(self, interval_s=None, logger=None, clock=None,
                 wall_clock=None):
        self.interval_s = float(
            config.STATS_INTERVAL_S if interval_s is None else interval_s)
        self.logger = logger or logging.getLogger("p3.stats")
        self.clock = clock or time.monotonic
        self.wall_clock = wall_clock or time.time

        # (dpid, port_no) -> (rx_bytes, tx_bytes, monotonic_ts)
        self.prev = {}
        # (dpid, port_no) -> {"rx_bps": ..., "tx_bps": ...}
        self.rates = {}
        # (u, v) -> bps；u 为交换机时取 tx，u 为主机时取对端交换机 rx
        self.directed_bps = {}
        # frozenset((u, v)) -> 链路指标
        self.link_state = {}
        self.history = deque(maxlen=config.HISTORY_MAXLEN)
        self.current = None

    # ------------------------------------------------------------------
    # 采集：发请求 / 处理回复
    # ------------------------------------------------------------------
    def request_stats(self, datapaths):
        """向所有已接入交换机发异步端口统计请求；返回发送数量。"""
        sent = 0
        for datapath in list(datapaths.values()):
            try:
                ofproto = datapath.ofproto
                parser = datapath.ofproto_parser
                request = parser.OFPPortStatsRequest(
                    datapath, 0, ofproto.OFPP_ANY)
                datapath.send_msg(request)
                sent += 1
            except Exception as exc:                         # noqa: BLE001
                self.logger.warning("发送端口统计请求失败 dpid=%s: %s",
                                    getattr(datapath, "id", "?"), exc)
        return sent

    def handle_reply(self, msg):
        """处理 ``EventOFPPortStatsReply.msg``；返回更新的端口数。"""
        dpid = msg.datapath.id
        now = self.clock()
        updated = 0
        for stat in msg.body:
            try:
                port_no = int(stat.port_no)
                rx_bytes = int(getattr(stat, "rx_bytes", 0))
                tx_bytes = int(getattr(stat, "tx_bytes", 0))
            except (TypeError, ValueError):
                continue
            key = (dpid, port_no)
            prev = self.prev.get(key)
            self.prev[key] = (rx_bytes, tx_bytes, now)
            updated += 1
            if prev is None:
                # 首轮只建基线，速率保持 0；否则会把累计值画成直线。
                continue
            delta_s = now - prev[2]
            if delta_s <= 0:
                continue
            raw_rx = max(0, (rx_bytes - prev[0]) * 8.0) / delta_s
            raw_tx = max(0, (tx_bytes - prev[1]) * 8.0) / delta_s
            old = self.rates.get(key, {"rx_bps": 0.0, "tx_bps": 0.0})
            alpha = config.EWMA_ALPHA
            self.rates[key] = {
                "rx_bps": alpha * raw_rx + (1.0 - alpha) * old["rx_bps"],
                "tx_bps": alpha * raw_tx + (1.0 - alpha) * old["tx_bps"],
            }
        return updated

    # ------------------------------------------------------------------
    # 端口速率 -> 图上的 measured 负载 / 链路利用率
    # ------------------------------------------------------------------
    def apply_graph(self, graph, port_resolver):
        """把端口速率写回 ``NetworkGraph`` 并刷新链路指标。

        ``port_resolver(u, v)`` 返回节点 ``u`` 通往 ``v`` 的本端端口号；
        未知端口返回 ``None``，对应方向按 0 处理，不崩溃。
        """
        directed = {}
        for u, v, link in graph.directed_edges():
            port = None
            try:
                port = port_resolver(u, v)
            except Exception as exc:                         # noqa: BLE001
                self.logger.debug("解析链路端口失败 %r->%r: %s", u, v, exc)
            bps = 0.0
            if port is not None:
                rate = self.rates.get((u, port) if isinstance(u, int)
                                      else (v, port))
                if rate is not None:
                    # 交换机发出的方向看 tx；主机发出的方向看交换机 rx。
                    bps = rate["tx_bps"] if isinstance(u, int) else rate["rx_bps"]
            directed[(u, v)] = bps
            try:
                graph.set_measured(u, v, bps / 1e6)
            except (KeyError, ValueError) as exc:
                self.logger.debug("写回 measured 失败 %r->%r: %s", u, v, exc)

        state = {}
        for u, v, link in graph.directed_edges():
            key = frozenset((u, v))
            if key in state:
                continue
            forward = directed.get((u, v), 0.0)
            reverse = directed.get((v, u), 0.0)
            capacity = float(link.capacity_mbps)
            utilization = (max(forward, reverse) / (capacity * 1e6) * 100.0
                           if capacity > 0 else 0.0)
            state[key] = {
                "a": u,
                "b": v,
                "capacity_mbps": capacity,
                "utilization": utilization,
                "tx_bps": forward,
                "rx_bps": reverse,
                "kind": link.kind,
            }
        self.directed_bps = directed
        self.link_state = state
        return state

    def link_for(self, a, b):
        return self.link_state.get(frozenset((a, b)))

    def summary(self):
        values = [item["utilization"] for item in self.link_state.values()]
        if not values:
            return {"max_utilization": 0.0, "avg_utilization": 0.0,
                    "link_count": 0}
        return {
            "max_utilization": max(values),
            "avg_utilization": sum(values) / len(values),
            "link_count": len(values),
        }

    # ------------------------------------------------------------------
    # 历史 / 当前值
    # ------------------------------------------------------------------
    def record(self, strategy, active_flows, ts=None):
        """追加一个历史点；返回该点（同时作为 current）。"""
        when = self.wall_clock() if ts is None else float(ts)
        summary = self.summary()
        point = {
            "ts": when,
            "time": _iso_time(when),
            "max_util": summary["max_utilization"],
            "avg_util": summary["avg_utilization"],
            "max_utilization": summary["max_utilization"],
            "avg_utilization": summary["avg_utilization"],
            "strategy": strategy,
            "active_flows": int(active_flows),
        }
        self.history.append(point)
        self.current = point
        return point

    def history_payload(self, limit=60):
        """最近 ``limit`` 个点；limit 越界时安全截断到 [0, maxlen]。"""
        maxlen = len(self.history)
        try:
            value = int(limit)
        except (TypeError, ValueError):
            value = 60
        value = max(0, min(value, maxlen))
        samples = list(self.history)[maxlen - value:] if value else []
        last = samples[-1] if samples else (self.current or {})
        return {
            "ok": True,
            "interval_s": self.interval_s,
            "count": len(samples),
            "samples": samples,
            "max_utilization": last.get("max_utilization", 0.0),
            "avg_utilization": last.get("avg_utilization", 0.0),
            "max_util": last.get("max_util", 0.0),
            "avg_util": last.get("avg_util", 0.0),
            "strategy": last.get("strategy"),
            "active_flows": last.get("active_flows", 0),
        }

    def current_payload(self, strategy=None, active_flows=None, ts=None):
        when = self.wall_clock() if ts is None else float(ts)
        summary = self.summary()
        return {
            "ok": True,
            "ts": when,
            "time": _iso_time(when),
            "max_utilization": summary["max_utilization"],
            "avg_utilization": summary["avg_utilization"],
            "max_util": summary["max_utilization"],
            "avg_util": summary["avg_utilization"],
            "strategy": strategy,
            "active_flows": active_flows,
            "link_count": summary["link_count"],
            "history_points": len(self.history),
        }
