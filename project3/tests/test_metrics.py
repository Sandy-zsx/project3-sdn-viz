# -*- coding: utf-8 -*-
"""M2-07：耗时分位数与策略统计。"""

from __future__ import annotations

import unittest

from ryu_app.algorithms.metrics import (StrategyMetrics, Timer, percentile)


class TestMetrics(unittest.TestCase):
    def test_percentile(self):
        values = [1.0, 2.0, 3.0, 4.0]
        self.assertEqual(percentile(values, 0), 1.0)
        self.assertEqual(percentile(values, 50), 2.5)
        self.assertEqual(percentile(values, 100), 4.0)
        self.assertEqual(percentile([], 95), 0.0)

    def test_strategy_metrics(self):
        metrics = StrategyMetrics()
        for value in (1.0, 2.0, 3.0):
            metrics.record("spf", value)
        summary = metrics.summary("spf")
        self.assertEqual(summary["count"], 3)
        self.assertAlmostEqual(summary["avg_ms"], 2.0)
        self.assertAlmostEqual(summary["p50_ms"], 2.0)
        self.assertEqual(metrics.summary("mst")["count"], 0)

    def test_timer(self):
        with Timer() as timer:
            pass
        self.assertGreaterEqual(timer.ms, 0.0)


if __name__ == "__main__":
    unittest.main()
