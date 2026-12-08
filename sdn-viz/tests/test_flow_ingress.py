#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""源主机入向边：单流强制源，以及 DFS 中间交换机不得被误判为源。"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend.flow_service import _infer_host_ingress, _topology_index
from topology_spec import normalize_spec


def build_spec():
    raw = {
        "version": 1, "name": "ingress",
        "switches": [
            {"name": "s1", "dpid": 1}, {"name": "s2", "dpid": 2},
            {"name": "s3", "dpid": 3}, {"name": "s4", "dpid": 4},
        ],
        "hosts": [
            {"name": "h1", "ip": "10.0.0.1/24",
             "mac": "00:00:00:00:00:01"},
            {"name": "h2", "ip": "10.0.0.2/24",
             "mac": "00:00:00:00:00:02"},
            {"name": "h3", "ip": "10.0.0.3/24",
             "mac": "00:00:00:00:00:03"},
        ],
        "links": [
            {"a": "s1", "b": "s2", "bw": 10, "delay_ms": 2, "loss": 0},
            {"a": "s2", "b": "s3", "bw": 10, "delay_ms": 2, "loss": 0},
            {"a": "s3", "b": "s4", "bw": 10, "delay_ms": 2, "loss": 0},
            {"a": "h1", "b": "s1", "bw": 10, "delay_ms": 2, "loss": 0},
            {"a": "h3", "b": "s3", "bw": 10, "delay_ms": 2, "loss": 0},
            {"a": "h2", "b": "s4", "bw": 10, "delay_ms": 2, "loss": 0},
        ],
    }
    return normalize_spec(raw)


def port_between(spec, a, b):
    for link in spec["links"]:
        if link["a"] == a and link["b"] == b:
            return link["port_a"]
        if link["a"] == b and link["b"] == a:
            return link["port_b"]
    raise AssertionError("no link %s-%s" % (a, b))


class IngressTest(unittest.TestCase):
    def setUp(self):
        self.spec = build_spec()
        self.index = _topology_index(self.spec)
        self.dst_mac = "00:00:00:00:00:02"
        # 模拟 DFS 路径 s1->s2->s3->s4，但本轮 s1 的 rate=0（源未采到）；
        # s3 是路径中间、恰好接了 h3 的交换机。
        self.flows = {self.dst_mac: {
            2: {"rate": 100.0,
                "outs": {port_between(self.spec, "s2", "s3")}},
            3: {"rate": 100.0,
                "outs": {port_between(self.spec, "s3", "s4")}},
            4: {"rate": 100.0, "outs": set()},
        }}

    def test_forced_source_lights_only_h1(self):
        rates = {}
        _infer_host_ingress(self.index, self.flows, rates,
                            forced_src="h1", forced_dst="h2")
        self.assertIn(("h1", "s1"), rates)
        self.assertNotIn(("h3", "s3"), rates)

    def test_missing_source_does_not_guess_intermediate_host(self):
        rates = {}
        _infer_host_ingress(self.index, self.flows, rates)
        self.assertNotIn(("h3", "s3"), rates)


if __name__ == "__main__":
    unittest.main()
