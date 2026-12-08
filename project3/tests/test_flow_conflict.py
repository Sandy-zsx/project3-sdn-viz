# -*- coding: utf-8 -*-
"""M3-06：同源同目的、不同 udp_dst 的流必须共存。"""

from __future__ import annotations

import unittest

import config
from tests.fakes import FakeReq, load_grid, make_app, make_rest, resp_json


class TestFlowConflict(unittest.TestCase):
    def setUp(self):
        self.app = load_grid(make_app())
        self.ctl = make_rest(self.app)
        self.first = self.route("f00001")
        self.second = self.route("f00002")

    def route(self, flow_id):
        status, body = resp_json(self.ctl.post_route(FakeReq({
            "src": "h1", "dst": "h4", "rate_mbps": 3,
            "duration_s": 10, "flow_id": flow_id,
        })))
        self.assertEqual(status, 200, body)
        return body

    def test_distinct_udp_ports_and_cookies(self):
        self.assertNotEqual(self.first["udp_dst"], self.second["udp_dst"])
        self.assertNotEqual(self.first["cookie"], self.second["cookie"])
        self.assertEqual(self.first["flow_seq"], 1)
        self.assertEqual(self.second["flow_seq"], 2)

    def test_rules_coexist_after_second_install(self):
        first_switches = {int(name[1:]) for name in self.first["switch_path"]}
        second_switches = {int(name[1:]) for name in self.second["switch_path"]}
        for dpid in first_switches & second_switches:
            adds = [m for m in self.app.datapaths[dpid].msgs
                    if m.kind == "flow_mod" and m.command == 0
                    and m.priority == config.RULE_PRIORITY_DATA]
            self.assertEqual(len(adds), 2)
            cookies = {m.cookie for m in adds}
            self.assertEqual(cookies, {int(self.first["cookie"], 16),
                                       int(self.second["cookie"], 16)})
            ports = {m.match.udp_dst for m in adds}
            self.assertEqual(ports, {self.first["udp_dst"],
                                     self.second["udp_dst"]})
            # 后下发的流没有删掉先下发的流。
            deletes = [m for m in self.app.datapaths[dpid].msgs
                       if m.kind == "flow_mod" and m.command == 3]
            self.assertEqual(deletes, [])

    def test_same_flow_id_is_rejected_not_overwritten(self):
        status, body = resp_json(self.ctl.post_route(FakeReq({
            "src": "h1", "dst": "h4", "rate_mbps": 3,
            "duration_s": 10, "flow_id": "f00001",
        })))
        self.assertEqual(status, 409)
        self.assertEqual(body["error"], "flow_exists")
        self.assertEqual(set(self.app.active_flows), {"f00001", "f00002"})


if __name__ == "__main__":
    unittest.main()
