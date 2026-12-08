# -*- coding: utf-8 -*-
"""算法耗时统计与分位数（M2-07 / M2-09）。

Ryu 事件循环里只做轻量的 ``perf_counter`` 记录；分位数在 REST 请求时对
小型 deque 排序，规模是策略数×样本数，不会阻塞 LLDP。
"""

from __future__ import annotations

import math
import time
from collections import deque


def now_ms():
    return time.perf_counter() * 1000.0


class Timer(object):
    """上下文管理器：``with Timer() as t: ...; t.ms``。"""

    def __init__(self):
        self.start = None
        self.ms = 0.0

    def __enter__(self):
        self.start = now_ms()
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.start is not None:
            self.ms = now_ms() - self.start
        return False


def percentile(values, p):
    """线性插值分位数；空序列返回 0.0。"""
    data = sorted(float(v) for v in values)
    if not data:
        return 0.0
    if p <= 0:
        return data[0]
    if p >= 100:
        return data[-1]
    rank = (len(data) - 1) * (float(p) / 100.0)
    low = int(math.floor(rank))
    high = int(math.ceil(rank))
    if low == high:
        return data[low]
    weight = rank - low
    return data[low] * (1.0 - weight) + data[high] * weight


class StrategyMetrics(object):
    """按策略保存最近 N 次单流决策耗时。"""

    def __init__(self, maxlen=256):
        self.maxlen = int(maxlen)
        self._samples = {}

    def record(self, strategy, elapsed_ms):
        samples = self._samples.get(strategy)
        if samples is None:
            samples = deque(maxlen=self.maxlen)
            self._samples[strategy] = samples
        samples.append(max(0.0, float(elapsed_ms)))

    def summary(self, strategy):
        samples = list(self._samples.get(strategy, ()))
        if not samples:
            return {"count": 0, "avg_ms": 0.0, "p50_ms": 0.0,
                    "p95_ms": 0.0, "max_ms": 0.0}
        return {
            "count": len(samples),
            "avg_ms": math.fsum(samples) / len(samples),
            "p50_ms": percentile(samples, 50),
            "p95_ms": percentile(samples, 95),
            "max_ms": max(samples),
        }

    def snapshot(self):
        return {strategy: self.summary(strategy)
                for strategy in sorted(self._samples)}

    def clear(self):
        self._samples.clear()
