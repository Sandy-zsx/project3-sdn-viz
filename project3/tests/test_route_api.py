# -*- coding: utf-8 -*-
"""M3-05 ~ M3-06：/api/route、DELETE、默认流替换与流冲突。"""

from __future__ import annotations

import unittest

import config
from ryu_app.flow_manager import data_cookie, default_cookie
from tests.fakes import (FakeReq, load_grid, make_app, make_rest,
                         resp_json)


def route_body(**overrides):
    body = {"src": "h1", "dst": "h4", "rate_mbps": 5,
            "duration_s": 10, "flow_id": "f00001"}
    body.update(overrides)
    return body


class RouteTestBase(unittest.TestCase):
    def setUp(self):
        self.app = load_grid(make_app())
        self.ctl = make_rest(self.app)

    def post(self, body):
        return resp_json(self.ctl.post_route(FakeReq(body)))

    def delete(self, flow_id):
        return resp_json(self.ctl.delete_route(FakeReq(), flow_id=flow_id))


class TestEngineSuppliedUdpPort(RouteTestBase):
    """M4：引擎维护端口池，控制器必须采纳候选端口并拒绝重复端口。"""

    def test_explicit_udp_port_is_honored(self):
        status, body = self.post(route_body(udp_dst=5500))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["udp_dst"], 5500)
        first = body["switch_path"][0]
        msg = [m for m in self.app.datapaths[int(first[1:])].msgs
               if m.kind == "flow_mod" and m.command == 0][0]
        self.assertEqual(msg.match.udp_dst, 5500)

    def test_invalid_udp_port_400(self):
        status, body = self.post(route_body(udp_dst=0))
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "invalid_udp_port")

    def test_duplicate_udp_port_409_then_reusable_after_delete(self):
        status, body = self.post(route_body(udp_dst=5501))
        self.assertEqual(status, 200, body)
        status, body = self.post(route_body(flow_id="f00002", udp_dst=5501))
        self.assertEqual(status, 409)
        self.assertEqual(body["error"], "udp_port_in_use")
        status, body = self.delete("f00001")
        self.assertEqual(status, 200, body)
        status, body = self.post(route_body(flow_id="f00002", udp_dst=5501))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["udp_dst"], 5501)


class TestRouteInstall(RouteTestBase):
    def test_route_returns_path_and_installs_one_rule_per_switch(self):
        status, body = self.post(route_body())
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        self.assertEqual(body["flow_id"], "f00001")
        self.assertEqual(body["strategy"], "spf")
        self.assertEqual(body["udp_dst"], config.IPERF_UDP_PORT_MIN)
        self.assertEqual(body["cookie"], "0x3b000001")
        self.assertEqual(body["flows_installed"], len(body["switch_path"]))
        self.assertGreaterEqual(body["compute_ms"], 0.0)

        for dpid in body["switch_path"]:
            messages = [m for m in self.app.datapaths[int(dpid[1:])].msgs
                        if m.kind == "flow_mod" and m.command == 0]
            self.assertEqual(len(messages), 1)
            msg = messages[0]
            self.assertEqual(msg.priority, config.RULE_PRIORITY_DATA)
            self.assertEqual(msg.cookie, data_cookie(1))
            self.assertEqual(msg.hard_timeout, 15)
            self.assertEqual(msg.match.udp_dst, body["udp_dst"])
            self.assertIn("in_port", msg.match.__dict__)

    def test_reserved_bandwidth_added_and_released(self):
        _status, body = self.post(route_body())
        # 路径两端的主机接入链路与第一条交换机链路都应预留 5 Mbps。
        self.assertAlmostEqual(self.app.net_graph.effective_mbps("h1", 1), 5.0)
        first_switch = int(body["switch_path"][0][1:])
        second_switch = int(body["switch_path"][1][1:])
        self.assertAlmostEqual(
            self.app.net_graph.effective_mbps(first_switch, second_switch), 5.0)

        status, deleted = self.delete("f00001")
        self.assertEqual(status, 200, deleted)
        self.assertEqual(deleted["removed"], body["flows_installed"])
        self.assertEqual(deleted["active_flows"], 0)
        self.assertAlmostEqual(self.app.net_graph.effective_mbps("h1", 1), 0.0)
        self.assertAlmostEqual(
            self.app.net_graph.effective_mbps(first_switch, second_switch), 0.0)

    def test_delete_sends_exact_data_cookie_only(self):
        _status, body = self.post(route_body())
        self.delete("f00001")
        for dpid in body["switch_path"]:
            deletes = [m for m in self.app.datapaths[int(dpid[1:])].msgs
                       if m.kind == "flow_mod" and m.command == 3]
            self.assertEqual(len(deletes), 1)
            self.assertEqual(deletes[0].cookie, data_cookie(1))
            self.assertEqual(deletes[0].cookie_mask, 0xFFFFFFFF)
            self.assertNotEqual(deletes[0].cookie,
                                config.COOKIE_DEFAULT_BASE)

    def test_duplicate_flow_id_409(self):
        self.assertEqual(self.post(route_body())[0], 200)
        status, body = self.post(route_body())
        self.assertEqual(status, 409)
        self.assertEqual(body["error"], "flow_exists")

    def test_unknown_host_404(self):
        status, body = self.post(route_body(src="h9"))
        self.assertEqual(status, 404)
        self.assertEqual(body["error"], "host_not_found")

    def test_unknown_flow_delete_404(self):
        status, body = self.delete("nope")
        self.assertEqual(status, 404)
        self.assertEqual(body["error"], "flow_not_found")

    def test_host_location_unknown_503(self):
        self.app.host_loc.pop(config.HOST_ADDR["h4"][1])
        status, body = self.post(route_body())
        self.assertEqual(status, 503)
        self.assertEqual(body["error"], "host_location_unknown")

    def test_invalid_parameters_400(self):
        for overrides in ({"rate_mbps": -1}, {"rate_mbps": "x"},
                          {"duration_s": 0}, {"duration_s": "x"},
                          {"flow_id": "bad id!"}, {"strategy": "nope"}):
            status, body = self.post(route_body(**overrides))
            self.assertEqual(status, 400, (overrides, body))
            self.assertFalse(body["ok"])

    def test_generated_flow_id(self):
        body = route_body()
        body.pop("flow_id")
        status, result = self.post(body)
        self.assertEqual(status, 200, result)
        self.assertTrue(result["flow_id"].startswith("f"))

    def test_duplicate_topology_event_does_not_delete_data_flow(self):
        _status, body = self.post(route_body())
        before = sum(1 for dpid in range(1, 17)
                     for m in self.app.datapaths[dpid].msgs
                     if m.kind == "flow_mod" and m.command == 3)
        self.app._on_topology_change("link_event_duplicate")
        after = sum(1 for dpid in range(1, 17)
                    for m in self.app.datapaths[dpid].msgs
                    if m.kind == "flow_mod" and m.command == 3)
        self.assertEqual(before, after)
        self.assertIn("f00001", self.app.active_flows)
        self.assertTrue(body["ok"])


class TestDefaultFlows(RouteTestBase):
    def test_refresh_installs_64_and_keeps_data_rules(self):
        _status, data = self.post(route_body())
        data_cookie_value = data_cookie(data["flow_seq"])
        installed = self.app._refresh_default_flows()
        self.assertEqual(installed, 64)
        self.assertEqual(self.app.default_flows_installed, 64)
        data_dpids = {int(name[1:]) for name in data["switch_path"]}

        for dpid in range(1, 17):
            msgs = self.app.datapaths[dpid].msgs
            default_adds = [m for m in msgs
                            if m.kind == "flow_mod" and m.command == 0
                            and m.priority == config.RULE_PRIORITY_DEFAULT]
            data_adds = [m for m in msgs
                         if m.kind == "flow_mod" and m.command == 0
                         and m.priority == config.RULE_PRIORITY_DATA]
            default_deletes = [m for m in msgs
                               if m.kind == "flow_mod" and m.command == 3
                               and m.cookie == config.COOKIE_DEFAULT_BASE]
            self.assertEqual(len(default_adds), 4)
            self.assertEqual(len(default_deletes), 1)
            # 数据流的规则仍在；默认流删除只碰 default cookie。
            self.assertEqual(len(data_adds), 1 if dpid in data_dpids else 0)
            self.assertTrue(all(m.cookie != data_cookie_value
                                for m in default_deletes))

    def test_default_cookie_matches_destination_ip(self):
        self.app._refresh_default_flows()
        installed = {rule.match["ipv4_dst"]: rule.cookie
                     for rule in self.app.flow_manager.last_default_rules}
        for ip in ("10.0.0.1", "10.0.0.2", "10.0.0.3", "10.0.0.4"):
            self.assertEqual(installed[ip], default_cookie(ip))


class TestStrategySwitch(RouteTestBase):
    def test_switch_affects_only_new_flows(self):
        _status, first = self.post(route_body())
        self.assertEqual(first["strategy"], "spf")
        status, body = resp_json(self.ctl.post_algo_switch(
            FakeReq({"strategy": "custom"})))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["strategy"], "custom")
        self.assertEqual(body["previous"], "spf")
        self.assertTrue(body["existing_flows_unchanged"])
        self.assertIn("已建流保持原路径", body["message"])

        self.assertEqual(self.app.active_flows["f00001"]["strategy"], "spf")
        status, second = self.post(route_body(flow_id="f00002"))
        self.assertEqual(status, 200, second)
        self.assertEqual(second["strategy"], "custom")

    def test_metrics_current_reports_reserved_and_release(self):
        _status, first = self.post(route_body())
        self.assertEqual(first["strategy"], "spf")
        status, current = resp_json(self.ctl.get_metrics_current(FakeReq()))
        self.assertEqual(status, 200, current)
        physical_links = len(first["path"]) - 1
        self.assertAlmostEqual(current["reserved_mbps_total"],
                               first["rate_mbps"] * physical_links)
        self.assertGreater(current["reserved_links"], 0)

        status, deleted = self.delete(first["flow_id"])
        self.assertEqual(status, 200, deleted)
        status, current = resp_json(self.ctl.get_metrics_current(FakeReq()))
        self.assertEqual(current["reserved_mbps_total"], 0)
        self.assertEqual(current["reserved_links"], 0)

    def test_invalid_strategy_400(self):
        status, body = resp_json(self.ctl.post_algo_switch(
            FakeReq({"strategy": "bad"})))
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "invalid_strategy")


if __name__ == "__main__":
    unittest.main()
