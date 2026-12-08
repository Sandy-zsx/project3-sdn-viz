#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""路径算法与通用流下发的单元测试（不接触真实 Ryu/Mininet）。"""
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import path_service, ryu_client  # noqa: E402


def make_spec():
    """4 台交换机：s1-s2-s3-s4，并带一条 s1-s3 捷径。

    BFS h1→h2 走 s1→s3→s4；DFS 最长应走 s1→s2→s3→s4。
    """
    return {
        "version": 1,
        "name": "path-test",
        "switches": [
            {"name": "s1", "dpid": 1},
            {"name": "s2", "dpid": 2},
            {"name": "s3", "dpid": 3},
            {"name": "s4", "dpid": 4},
        ],
        "hosts": [
            {"name": "h1", "ip": "10.0.0.1/24", "mac": "00:00:00:00:00:01"},
            {"name": "h2", "ip": "10.0.0.2/24", "mac": "00:00:00:00:00:02"},
        ],
        "links": [
            {"a": "s1", "b": "s2", "port_a": 1, "port_b": 1},
            {"a": "s2", "b": "s3", "port_a": 2, "port_b": 1},
            {"a": "s3", "b": "s4", "port_a": 2, "port_b": 1},
            {"a": "s1", "b": "s3", "port_a": 2, "port_b": 3},
            {"a": "s1", "b": "h1", "port_a": 3, "port_b": 1},
            {"a": "s4", "b": "h2", "port_a": 2, "port_b": 1},
        ],
    }


def make_snapshot(discovered=True):
    return {
        "ok": True,
        "source": "live",
        "switches": [
            {"name": "s1", "dpid": 1, "discovered": True},
            {"name": "s2", "dpid": 2, "discovered": True},
            {"name": "s3", "dpid": 3, "discovered": True},
            {"name": "s4", "dpid": 4, "discovered": True},
        ],
        "hosts": [
            {"name": "h1", "discovered": discovered,
             "discovered_switch": "s1" if discovered else None,
             "discovered_port": 3 if discovered else None},
            {"name": "h2", "discovered": discovered,
             "discovered_switch": "s4" if discovered else None,
             "discovered_port": 2 if discovered else None},
        ],
        "links": [
            {"a": "s1", "b": "s2", "port_a": 1, "port_b": 1},
            {"a": "s2", "b": "s3", "port_a": 2, "port_b": 1},
            {"a": "s3", "b": "s4", "port_a": 2, "port_b": 1},
            {"a": "s1", "b": "s3", "port_a": 2, "port_b": 3},
            {"a": "s1", "b": "h1", "port_a": 3, "port_b": 1},
            {"a": "s4", "b": "h2", "port_a": 2, "port_b": 1},
        ],
    }


class ComputePathTest(unittest.TestCase):
    def setUp(self):
        self.spec = make_spec()

    def test_bfs_is_shortest(self):
        data = path_service.compute_path(self.spec, "h1", "h2", mode="bfs")
        self.assertEqual(data["path"], ["h1", "s1", "s3", "s4", "h2"])
        self.assertEqual(data["sw_path"], [1, 3, 4])
        self.assertTrue(data["completed"])
        self.assertIsNone(data["paths_enumerated"])

    def test_dfs_is_longest(self):
        data = path_service.compute_path(self.spec, "h1", "h2", mode="dfs")
        self.assertEqual(data["path"],
                         ["h1", "s1", "s2", "s3", "s4", "h2"])
        self.assertEqual(data["sw_path"], [1, 2, 3, 4])
        self.assertTrue(data["completed"])
        self.assertEqual(data["stop_reason"], "exhausted")

    def test_dfs_budget_is_reported(self):
        # 先沿 s1→s2→s3→s4 找到最长路径，回溯到 s1 再走捷径时命中预算。
        data = path_service.compute_path(self.spec, "h1", "h2", mode="dfs",
                                         max_states=5)
        self.assertFalse(data["completed"])
        self.assertEqual(data["stop_reason"], "state_limit")
        self.assertEqual(data["path"], ["h1", "s1", "s2", "s3", "s4", "h2"])

    def test_same_switch(self):
        spec = {
            "switches": [{"name": "s1", "dpid": 1}],
            "hosts": [{"name": "h1", "mac": "00:00:00:00:00:01"},
                      {"name": "h2", "mac": "00:00:00:00:00:02"}],
            "links": [
                {"a": "s1", "b": "h1", "port_a": 1, "port_b": 1},
                {"a": "s1", "b": "h2", "port_a": 2, "port_b": 1},
            ],
        }
        data = path_service.compute_path(spec, "h1", "h2", mode="dfs")
        self.assertEqual(data["path"], ["h1", "s1", "h2"])
        self.assertEqual(data["sw_path"], [1])

    def test_unknown_host_and_same_host(self):
        with self.assertRaises(path_service.PathError) as ctx:
            path_service.compute_path(self.spec, "ghost", "h2")
        self.assertEqual(ctx.exception.code, "unknown_host")
        with self.assertRaises(path_service.PathError) as ctx:
            path_service.compute_path(self.spec, "h1", "h1")
        self.assertEqual(ctx.exception.code, "same_host")

    def test_invalid_mode(self):
        with self.assertRaises(path_service.PathError) as ctx:
            path_service.compute_path(self.spec, "h1", "h2", mode="dijkstra")
        self.assertEqual(ctx.exception.code, "invalid_mode")


class AttachmentTest(unittest.TestCase):
    def test_discovered_port_wins(self):
        info = path_service.resolve_attachment(
            make_spec(), make_snapshot(True), "h1")
        self.assertEqual(info, ("s1", 3, "00:00:00:00:00:01", "discovered"))

    def test_spec_fallback_when_not_discovered(self):
        info = path_service.resolve_attachment(
            make_spec(), make_snapshot(False), "h1")
        self.assertEqual(info, ("s1", 3, "00:00:00:00:00:01", "spec"))

    def test_mismatch_is_rejected(self):
        snapshot = make_snapshot(True)
        snapshot["hosts"][0]["discovered_switch"] = "s3"
        with self.assertRaises(path_service.PathError) as ctx:
            path_service.resolve_attachment(make_spec(), snapshot, "h1")
        self.assertEqual(ctx.exception.code, "host_attachment_mismatch")


class ApplyClearTest(unittest.TestCase):
    def setUp(self):
        self.spec = make_spec()
        self.snapshot = make_snapshot(True)
        self.added = []
        self.deleted = []

        def fake_add(dpid, match, actions, **kwargs):
            self.added.append((dpid, match, actions, kwargs))
            return {"ok": True}

        def fake_delete(dpid, cookie=0xD20D, match=None, cookie_mask=None):
            self.deleted.append((dpid, match, cookie, cookie_mask))
            return {"ok": True}

        self.patches = [
            mock.patch.object(path_service.ryu_client, "get_switches",
                              return_value=[1, 2, 3, 4]),
            mock.patch.object(path_service.ryu_client, "add_flow",
                              side_effect=fake_add),
            mock.patch.object(path_service.ryu_client, "delete_flow",
                              side_effect=fake_delete),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()

    def test_apply_installs_forward_flows(self):
        data = path_service.apply_path(self.spec, self.snapshot, "h1", "h2",
                                       mode="bfs")
        self.assertTrue(data["ok"])
        self.assertEqual(data["flows_installed"], 3)
        # h1→s1→s3→s4→h2：s1:2、s3:2、s4:2
        self.assertEqual([(x[0], x[2][0]["port"]) for x in self.added],
                         [(1, 2), (3, 2), (4, 2)])
        for _, match, _, kwargs in self.added:
            self.assertEqual(match, {"eth_dst": "00:00:00:00:00:02"})
            self.assertEqual(kwargs["priority"], 150)
            self.assertEqual(kwargs["cookie"], 0xD20D)
            self.assertEqual(kwargs["idle_timeout"], 30)
        # 每条新流前先删同 MAC 的旧流
        self.assertEqual(len(self.deleted), 3)

    def test_apply_bidirectional_installs_reverse(self):
        data = path_service.apply_path(self.spec, self.snapshot, "h1", "h2",
                                       mode="bfs", bidirectional=True)
        self.assertEqual(data["flows_installed"], 6)
        reverse = [x for x in self.added
                   if x[1] == {"eth_dst": "00:00:00:00:00:01"}]
        self.assertEqual([(x[0], x[2][0]["port"]) for x in reverse],
                         [(4, 1), (3, 3), (1, 3)])

    def test_apply_rejects_offline_switch(self):
        with mock.patch.object(path_service.ryu_client, "get_switches",
                               return_value=[1, 2]):
            with self.assertRaises(path_service.PathError) as ctx:
                path_service.apply_path(self.spec, self.snapshot, "h1", "h2")
        self.assertEqual(ctx.exception.code, "switch_offline")
        self.assertEqual(self.added, [])

    def test_clear_pair_only_deletes_both_macs(self):
        data = path_service.clear_paths(self.spec, self.snapshot, "h1", "h2",
                                        bidirectional=True)
        self.assertTrue(data["ok"])
        self.assertEqual(sorted(data["macs"]),
                         ["00:00:00:00:00:01", "00:00:00:00:00:02"])
        self.assertEqual(len(self.deleted), 8)  # 2 MAC × 4 在线交换机
        self.assertEqual(data["delete_requests"], 8)


class RyuEmptyResponseTest(unittest.TestCase):
    def test_empty_body_is_ok(self):
        class Resp:
            ok = True
            status_code = 200
            content = b""
            text = ""

        with mock.patch.object(ryu_client.requests, "request",
                               return_value=Resp()):
            result = ryu_client.add_flow(
                1, {"eth_dst": "00:00:00:00:00:01"},
                [{"type": "OUTPUT", "port": 2}])
        self.assertTrue(result["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
