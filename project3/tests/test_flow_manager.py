# -*- coding: utf-8 -*-
"""M3-01 ~ M3-04：流表常量、路径规划、默认流与精确删除。"""

from __future__ import annotations

import unittest

import config
from ryu_app.flow_manager import (DATA, DEFAULT, FlowError, FlowManager,
                                  cookie_kind, data_cookie, data_match,
                                  default_cookie, default_match, hard_timeout_for,
                                  parse_cookie)
from ryu_app.graph import NetworkGraph
from tests.fakes import FakeDatapath, grid_adjacency, grid_port_map


def build_grid_graph():
    """4×4 交换机图 + h1..h4 主机接入（主机端口=交换机最大端口+1）。"""
    graph = NetworkGraph(capacity_mbps=config.BW_CAPACITY_MBPS)
    adjacency = grid_adjacency()
    ports = grid_port_map(adjacency)
    for dpid in sorted(adjacency):
        graph.add_node(dpid)
    for a in sorted(adjacency):
        for b in sorted(adjacency[a]):
            if a < b:
                graph.add_link(a, b, kind="switch")

    host_ports = {}
    host_switches = {}
    for name, (row, col) in config.HOST_POS.items():
        dpid = row * config.GRID_COLS + col + 1
        port = max(ports[(dpid, nbr)] for nbr in adjacency[dpid]) + 1
        host_ports[name] = port
        host_switches[name] = dpid
        graph.add_link(name, dpid, kind="host")
    return graph, host_ports, host_switches


class TestCookiesAndMatch(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(config.RULE_PRIORITY_DATA, 200)
        self.assertEqual(config.RULE_PRIORITY_DEFAULT, 100)
        self.assertEqual(config.COOKIE_DATA_BASE, 0x3B000000)
        self.assertEqual(config.COOKIE_DEFAULT_BASE, 0x3B100000)
        self.assertEqual(config.COOKIE_MASK, 0xFFFF0000)

    def test_data_cookie_round_trip(self):
        for seq in (0, 1, 17, 65535):
            cookie = data_cookie(seq)
            self.assertEqual(cookie & config.COOKIE_MASK,
                             config.COOKIE_DATA_BASE)
            parsed = parse_cookie(cookie)
            self.assertEqual(parsed["kind"], DATA)
            self.assertEqual(parsed["seq"], seq)

    def test_default_cookie_is_stable_and_distinct(self):
        a = default_cookie("10.0.0.1")
        b = default_cookie("10.0.0.1")
        c = default_cookie("10.0.0.4")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertEqual(cookie_kind(a), DEFAULT)
        self.assertEqual(parse_cookie(a)["hash"], a & 0xFFFF)

    def test_foreign_cookie_not_confused(self):
        self.assertEqual(cookie_kind(0), "foreign")
        self.assertEqual(cookie_kind(0x2B000001), "foreign")
        self.assertIsNone(parse_cookie(0x12345678)["value"])

    def test_data_match_has_all_fields(self):
        match = data_match("10.0.0.1", "10.0.0.4", 5001, 3)
        self.assertEqual(match["eth_type"], 0x0800)
        self.assertEqual(match["ip_proto"], 17)
        self.assertEqual(match["ipv4_src"], "10.0.0.1")
        self.assertEqual(match["ipv4_dst"], "10.0.0.4")
        self.assertEqual(match["udp_dst"], 5001)
        self.assertEqual(match["in_port"], 3)

    def test_default_match_has_no_udp_or_in_port(self):
        match = default_match("10.0.0.4")
        self.assertEqual(match, {"eth_type": 0x0800, "ipv4_dst": "10.0.0.4"})

    def test_hard_timeout(self):
        self.assertEqual(hard_timeout_for(10), 15)
        self.assertEqual(hard_timeout_for(10.2), 16)
        with self.assertRaises(ValueError):
            hard_timeout_for(0)


class TestDataRules(unittest.TestCase):
    def setUp(self):
        self.graph, self.host_ports, self.host_switches = build_grid_graph()
        self.ports = grid_port_map(grid_adjacency())

    def resolver(self, dpid, neighbor):
        if isinstance(neighbor, str):
            if self.host_switches.get(neighbor) == dpid:
                return self.host_ports[neighbor]
            return None
        return self.ports.get((dpid, neighbor))

    def test_one_rule_per_switch(self):
        rules = FlowManager.plan_data_rules(
            ["h1", 1, 2, 3, 4, "h2"], "10.0.0.1", "10.0.0.2",
            5001, 7, 10, self.resolver)
        self.assertEqual([r.dpid for r in rules], [1, 2, 3, 4])
        self.assertEqual(rules[0].in_port, self.host_ports["h1"])
        self.assertEqual(rules[0].out_port, self.ports[(1, 2)])
        self.assertEqual(rules[-1].in_port, self.ports[(4, 3)])
        self.assertEqual(rules[-1].out_port, self.host_ports["h2"])
        for rule in rules:
            self.assertEqual(rule.priority, 200)
            self.assertEqual(rule.match["udp_dst"], 5001)
            self.assertEqual(rule.hard_timeout, 15)
            self.assertEqual(rule.cookie, data_cookie(7))

    def test_unknown_port_fails_closed(self):
        with self.assertRaises(FlowError) as ctx:
            FlowManager.plan_data_rules(
                ["h1", 1, 999, "h4"], "10.0.0.1", "10.0.0.4",
                5001, 1, 10, self.resolver)
        self.assertEqual(ctx.exception.status, 503)

    def test_install_sends_flow_mods(self):
        datapaths = {dpid: FakeDatapath(dpid) for dpid in range(1, 17)}
        rules = FlowManager.plan_data_rules(
            ["h1", 1, 2, 3, 4, "h2"], "10.0.0.1", "10.0.0.2",
            5001, 1, 10, self.resolver)
        manager = FlowManager()
        self.assertEqual(manager.install_data_rules(datapaths, rules), 4)
        for dpid in (1, 2, 3, 4):
            msg = datapaths[dpid].msgs[-1]
            self.assertEqual(msg.kind, "flow_mod")
            self.assertEqual(msg.command, 0)
            self.assertEqual(msg.priority, 200)
            self.assertEqual(msg.cookie, data_cookie(1))
            self.assertEqual(msg.hard_timeout, 15)
            self.assertEqual(msg.instructions[0].actions[0].port,
                             [r.out_port for r in rules if r.dpid == dpid][0])
            self.assertEqual(msg.match.udp_dst, 5001)

    def test_missing_datapath_fails_before_any_send(self):
        datapaths = {1: FakeDatapath(1)}
        rules = FlowManager.plan_data_rules(
            ["h1", 1, 2, 3, 4, "h2"], "10.0.0.1", "10.0.0.2",
            5001, 1, 10, self.resolver)
        with self.assertRaises(FlowError) as ctx:
            FlowManager().install_data_rules(datapaths, rules)
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(datapaths[1].msgs, [])


class TestDefaultRules(unittest.TestCase):
    def setUp(self):
        self.graph, self.host_ports, self.host_switches = build_grid_graph()
        self.ports = grid_port_map(grid_adjacency())
        self.hosts = []
        for name, (row, col) in config.HOST_POS.items():
            self.hosts.append({
                "name": name,
                "ip": config.HOST_ADDR[name][0].split("/")[0],
                "dpid": row * config.GRID_COLS + col + 1,
                "port": self.host_ports[name],
            })

    def resolver(self, dpid, neighbor):
        if isinstance(neighbor, str):
            if self.host_switches.get(neighbor) == dpid:
                return self.host_ports[neighbor]
            return None
        return self.ports.get((dpid, neighbor))

    def test_four_destinations_times_sixteen_switches(self):
        rules = FlowManager.plan_default_rules(
            self.graph, self.hosts, self.resolver)
        self.assertEqual(len(rules), 64)
        by_ip = {}
        for rule in rules:
            self.assertEqual(rule.priority, 100)
            self.assertEqual(rule.hard_timeout, 0)
            self.assertNotIn("udp_dst", rule.match)
            by_ip.setdefault(rule.match["ipv4_dst"], set()).add(rule.dpid)
        self.assertEqual(set(by_ip), {"10.0.0.1", "10.0.0.2",
                                      "10.0.0.3", "10.0.0.4"})
        for dpids in by_ip.values():
            self.assertEqual(dpids, set(range(1, 17)))

    def test_default_install_deletes_only_default_cookie(self):
        datapaths = {dpid: FakeDatapath(dpid) for dpid in range(1, 17)}
        manager = FlowManager()
        rules = manager.plan_default_rules(
            self.graph, self.hosts, self.resolver)
        self.assertEqual(manager.install_default_rules(datapaths, rules), 64)
        for dpid, datapath in datapaths.items():
            deletes = [m for m in datapath.msgs
                       if m.kind == "flow_mod" and m.command == 3]
            adds = [m for m in datapath.msgs
                    if m.kind == "flow_mod" and m.command == 0]
            self.assertEqual(len(deletes), 1)
            self.assertEqual(deletes[0].cookie, config.COOKIE_DEFAULT_BASE)
            self.assertEqual(deletes[0].cookie_mask, config.COOKIE_MASK)
            self.assertEqual(len(adds), 4)
            self.assertEqual({m.cookie for m in adds},
                             {default_cookie("10.0.0.%d" % i)
                              for i in range(1, 5)})
        self.assertEqual(manager.installed_defaults, 64)


class TestDelete(unittest.TestCase):
    def test_delete_data_uses_exact_cookie(self):
        datapaths = {1: FakeDatapath(1), 2: FakeDatapath(2)}
        manager = FlowManager()
        cookie = data_cookie(9)
        self.assertEqual(manager.delete_data_flow(datapaths, cookie, [1, 2]), 2)
        for datapath in datapaths.values():
            msg = datapath.msgs[0]
            self.assertEqual(msg.kind, "flow_mod")
            self.assertEqual(msg.command, 3)
            self.assertEqual(msg.cookie, cookie)
            self.assertEqual(msg.cookie_mask, 0xFFFFFFFF)
        # 数据流删除消息的 cookie 永远不会被误判成默认流。
        self.assertEqual(cookie_kind(datapaths[1].msgs[0].cookie), DATA)


if __name__ == "__main__":
    unittest.main()
