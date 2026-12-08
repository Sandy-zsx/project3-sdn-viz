# -*- coding: utf-8 -*-
"""``topo/link_metrics.py`` 的单元测试（不需要 root / Mininet 运行）。"""

import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from topo import link_metrics as lm


class TestLossConversion(unittest.TestCase):
    def test_ratio_to_percent(self):
        self.assertEqual(lm.loss_ratio_to_percent(0.0), 0.0)
        self.assertEqual(lm.loss_ratio_to_percent(0.001), 0.1)
        self.assertEqual(lm.loss_ratio_to_percent(0.01), 1.0)
        self.assertEqual(lm.loss_ratio_to_percent(1.0), 100.0)

    def test_percent_to_ratio(self):
        self.assertEqual(lm.loss_percent_to_ratio(0.1), 0.001)
        self.assertEqual(lm.loss_percent_to_ratio(100.0), 1.0)

    def test_invalid_loss(self):
        for bad in (-0.1, 1.1):
            with self.assertRaises(ValueError):
                lm.loss_ratio_to_percent(bad)
        for bad in (-1, 101):
            with self.assertRaises(ValueError):
                lm.loss_percent_to_ratio(bad)


class TestDelayConversion(unittest.TestCase):
    def test_delay_string(self):
        self.assertEqual(lm.delay_to_tclink(2), "2ms")
        self.assertEqual(lm.delay_to_tclink(2.0), "2ms")
        self.assertEqual(lm.delay_to_tclink(0.5), "0.5ms")
        self.assertEqual(lm.delay_to_tclink(0), "0ms")

    def test_negative_delay(self):
        with self.assertRaises(ValueError):
            lm.delay_to_tclink(-1)


class TestLinkMetric(unittest.TestCase):
    def test_symmetric(self):
        forward = lm.link_metric("s1", "s2")
        backward = lm.link_metric("s2", "s1")
        self.assertEqual(forward, backward)
        self.assertEqual(forward["key"], "s1-s2")
        self.assertEqual(forward["a"], "s1")
        self.assertEqual(forward["b"], "s2")

    def test_small_profile_capacity(self):
        metric = lm.link_metric("s1", "s2", profile="small")
        self.assertEqual(metric["bw_mbps"], config.PROFILES["small"]["link_capacity_mbps"])
        self.assertEqual(metric["tclink"]["bw"], metric["bw_mbps"])
        self.assertEqual(metric["tclink"]["delay"], "2ms")
        self.assertEqual(metric["tclink"]["loss"], 0.0)

    def test_large_profile_capacity(self):
        metric = lm.link_metric("s1", "s2", profile="large")
        self.assertEqual(metric["bw_mbps"], 50)

    def test_tclink_loss_percent(self):
        kwargs = lm.tclink_kwargs("s1", "s2", loss_ratio=0.001)
        self.assertEqual(kwargs["loss"], 0.1)
        self.assertEqual(kwargs["bw"], 10)
        self.assertEqual(kwargs["delay"], "2ms")

    def test_explicit_override(self):
        metric = lm.link_metric("s1", "s2", capacity_mbps=50, delay_ms=5,
                                loss_ratio=0.02)
        self.assertEqual(metric["bw_mbps"], 50.0)
        self.assertEqual(metric["delay_ms"], 5.0)
        self.assertEqual(metric["loss_percent"], 2.0)

    def test_invalid_capacity(self):
        with self.assertRaises(ValueError):
            lm.link_metric("s1", "s2", capacity_mbps=0)

    def test_natural_key_order(self):
        self.assertEqual(lm.link_key("s10", "s2"), ("s2", "s10"))
        self.assertEqual(lm.link_key("s2", "s10"), ("s2", "s10"))

    def test_host_link_metric(self):
        metric = lm.host_link_metric("h1", "s1")
        self.assertEqual(metric["key"], "h1-s1")
        self.assertEqual(metric["bw_mbps"], config.BW_CAPACITY_MBPS)


if __name__ == "__main__":
    unittest.main()
