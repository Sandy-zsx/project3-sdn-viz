#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""topology_spec.normalize_spec 的校验与规范化测试（纯标准库）。"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from topology_spec import (  # noqa: E402
    SpecError,
    host_switch_map,
    normalize_spec,
    switch_switch_links,
)


def base_spec(**overrides):
    spec = {
        "version": 1,
        "name": "tiny",
        "switches": [{"name": "s1", "dpid": 1}],
        "hosts": [{"name": "h1", "ip": "10.0.0.1/24",
                   "mac": "00:00:00:00:00:01"}],
        "links": [{"a": "s1", "b": "h1", "bw": 100, "delay_ms": 2, "loss": 0}],
    }
    spec.update(overrides)
    return spec


class NormalizeValidTest(unittest.TestCase):
    def test_minimal_fills_ports_and_positions(self):
        spec = normalize_spec(base_spec())
        self.assertEqual(len(spec["switches"]), 1)
        self.assertEqual(len(spec["hosts"]), 1)
        link = spec["links"][0]
        self.assertEqual((link["port_a"], link["port_b"]), (1, 1))
        self.assertEqual(link["bw"], 100.0)
        self.assertEqual(link["delay_ms"], 2.0)
        self.assertEqual(link["loss"], 0.0)
        for node in spec["switches"] + spec["hosts"]:
            self.assertIsInstance(node["x"], float)
            self.assertIsInstance(node["y"], float)

    def test_auto_dpid_ip_mac(self):
        raw = base_spec()
        raw["switches"] = [{"name": "s7"}]
        raw["hosts"] = [{"name": "h1"}]
        raw["links"] = [{"a": "s7", "b": "h1"}]
        spec = normalize_spec(raw)
        self.assertEqual(spec["switches"][0]["dpid"], 7)
        self.assertEqual(spec["hosts"][0]["ip"], "10.0.0.1/24")
        self.assertEqual(spec["hosts"][0]["mac"], "00:00:00:00:00:01")

    def test_ip_normalized_to_network(self):
        raw = base_spec()
        raw["hosts"][0]["ip"] = "10.0.0.9/24"
        spec = normalize_spec(raw)
        self.assertEqual(spec["hosts"][0]["ip"], "10.0.0.9/24")

    def test_ports_auto_allocated_after_explicit(self):
        raw = {
            "version": 1, "name": "two",
            "switches": [{"name": "s1", "dpid": 1}],
            "hosts": [
                {"name": "h1", "ip": "10.0.0.1/24", "mac": "00:00:00:00:00:01"},
                {"name": "h2", "ip": "10.0.0.2/24", "mac": "00:00:00:00:00:02"},
            ],
            "links": [
                {"a": "s1", "b": "h1", "port_a": 1, "port_b": 1},
                {"a": "s1", "b": "h2"},
            ],
        }
        spec = normalize_spec(raw)
        ports = {link["b"]: link["port_a"] for link in spec["links"]}
        self.assertEqual(ports["h1"], 1)
        self.assertEqual(ports["h2"], 2)

    def test_helpers(self):
        raw = {
            "version": 1, "name": "helpers",
            "switches": [{"name": "s1", "dpid": 1},
                         {"name": "s2", "dpid": 2}],
            "hosts": [{"name": "h1", "ip": "10.0.0.1/24",
                       "mac": "00:00:00:00:00:01"}],
            "links": [
                {"a": "s1", "b": "s2", "port_a": 3, "port_b": 4},
                {"a": "s1", "b": "h1", "port_a": 2, "port_b": 1},
            ],
        }
        spec = normalize_spec(raw)
        mapping = host_switch_map(spec)
        self.assertEqual(mapping["h1"], ("s1", 2, 1))
        sw_links = switch_switch_links(spec)
        self.assertEqual(len(sw_links), 1)
        self.assertEqual(sw_links[0]["a"], "s1")
        self.assertEqual(sw_links[0]["b"], "s2")


class NormalizeInvalidTest(unittest.TestCase):
    def assert_fails(self, raw, fragment):
        with self.assertRaises(SpecError) as ctx:
            normalize_spec(raw)
        self.assertIn(fragment, str(ctx.exception))

    def test_not_a_dict(self):
        with self.assertRaises(SpecError):
            normalize_spec([])

    def test_missing_lists(self):
        self.assert_fails({}, "spec.switches 必须是数组")

    def test_empty_switches(self):
        raw = base_spec(switches=[])
        self.assert_fails(raw, "至少需要 1 台交换机")

    def test_empty_hosts(self):
        raw = base_spec(hosts=[])
        self.assert_fails(raw, "至少需要 1 台主机")

    def test_bad_name(self):
        raw = base_spec()
        raw["switches"][0]["name"] = "1bad"
        self.assert_fails(raw, "不合法")

    def test_duplicate_name(self):
        raw = base_spec()
        raw["hosts"][0]["name"] = "s1"
        self.assert_fails(raw, "节点名重复")

    def test_duplicate_dpid(self):
        raw = base_spec()
        raw["switches"].append({"name": "s2", "dpid": 1})
        raw["links"].append({"a": "s2", "b": "h1"})
        self.assert_fails(raw, "dpid 重复")

    def test_duplicate_ip(self):
        raw = base_spec()
        raw["hosts"].append({"name": "h2", "ip": "10.0.0.1/24",
                             "mac": "00:00:00:00:00:02"})
        raw["links"].append({"a": "s1", "b": "h2"})
        self.assert_fails(raw, "IP 重复")

    def test_duplicate_mac(self):
        raw = base_spec()
        raw["hosts"].append({"name": "h2", "ip": "10.0.0.2/24",
                             "mac": "00:00:00:00:00:01"})
        raw["links"].append({"a": "s1", "b": "h2"})
        self.assert_fails(raw, "MAC 重复")

    def test_bad_ip(self):
        raw = base_spec()
        raw["hosts"][0]["ip"] = "10.0.0.300/24"
        self.assert_fails(raw, "ip 不合法")

    def test_bad_mac(self):
        raw = base_spec()
        raw["hosts"][0]["mac"] = "zz:00:00:00:00:01"
        self.assert_fails(raw, "mac 不合法")

    def test_host_without_link(self):
        raw = base_spec()
        raw["hosts"].append({"name": "h2", "ip": "10.0.0.2/24",
                             "mac": "00:00:00:00:00:02"})
        self.assert_fails(raw, "必须且只能有一条链路")

    def test_host_with_two_links(self):
        raw = base_spec()
        raw["switches"].append({"name": "s2", "dpid": 2})
        raw["links"].append({"a": "s2", "b": "h1"})
        self.assert_fails(raw, "必须且只能有一条链路")

    def test_host_host_link(self):
        raw = base_spec()
        raw["hosts"].append({"name": "h2", "ip": "10.0.0.2/24",
                             "mac": "00:00:00:00:00:02"})
        raw["links"] = [{"a": "h1", "b": "h2"}]
        self.assert_fails(raw, "主机之间不能直连")

    def test_self_link(self):
        raw = base_spec()
        raw["links"].append({"a": "s1", "b": "s1"})
        self.assert_fails(raw, "不能连接节点自身")

    def test_duplicate_link(self):
        raw = base_spec()
        raw["links"].append({"a": "h1", "b": "s1"})
        self.assert_fails(raw, "重复链路")

    def test_unknown_endpoint(self):
        raw = base_spec()
        raw["links"].append({"a": "s1", "b": "ghost"})
        self.assert_fails(raw, "不存在")

    def test_disconnected(self):
        raw = base_spec()
        raw["switches"].append({"name": "s2", "dpid": 2})
        raw["hosts"].append({"name": "h2", "ip": "10.0.0.2/24",
                             "mac": "00:00:00:00:00:02"})
        raw["links"].append({"a": "s2", "b": "h2"})
        self.assert_fails(raw, "拓扑不连通")

    def test_bw_out_of_range(self):
        raw = base_spec()
        raw["links"][0]["bw"] = 0
        self.assert_fails(raw, "bw 不能小于 1")

    def test_delay_out_of_range(self):
        raw = base_spec()
        raw["links"][0]["delay_ms"] = 1001
        self.assert_fails(raw, "delay_ms 不能大于 1000")

    def test_loss_out_of_range(self):
        raw = base_spec()
        raw["links"][0]["loss"] = 1.5
        self.assert_fails(raw, "loss 不能大于 1")

    def test_port_conflict(self):
        raw = {
            "version": 1, "name": "ports",
            "switches": [{"name": "s1", "dpid": 1}],
            "hosts": [
                {"name": "h1", "ip": "10.0.0.1/24", "mac": "00:00:00:00:00:01"},
                {"name": "h2", "ip": "10.0.0.2/24", "mac": "00:00:00:00:00:02"},
            ],
            "links": [
                {"a": "s1", "b": "h1", "port_a": 1},
                {"a": "s1", "b": "h2", "port_a": 1},
            ],
        }
        self.assert_fails(raw, "端口 1 被重复使用")

    def test_too_many_nodes(self):
        switches = [{"name": "s%d" % i, "dpid": i} for i in range(1, 65)]
        raw = {
            "version": 1, "name": "big",
            "switches": switches,
            "hosts": [{"name": "h1", "ip": "10.0.0.1/24",
                       "mac": "00:00:00:00:00:01"}],
            "links": [{"a": "s1", "b": "h1"}],
        }
        self.assert_fails(raw, "节点数超过上限")

    def test_too_many_links(self):
        raw = base_spec()
        raw["links"] = [{"a": "s1", "b": "h1"}] * 257
        self.assert_fails(raw, "链路数超过上限")

    def test_unsupported_version(self):
        raw = base_spec(version=2)
        self.assert_fails(raw, "不支持的 spec.version")


if __name__ == "__main__":
    unittest.main(verbosity=2)
