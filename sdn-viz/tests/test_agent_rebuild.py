#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""agent v1.4 拓扑重建的单元测试：不依赖 root / Mininet 运行时。

用假节点替换真实 Mininet 网络，覆盖：
  * spec -> Topo 的端口 / TCLink 参数 / dpid 映射
  * 重建状态机（成功、失败回滚、并发拒绝）
  * 重建期间拒绝新任务
  * HTTP 接口（/spec、/topology/apply、/topology/apply/{id}）
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import mininet_agent  # noqa: E402
from mininet_agent import Agent, Handler  # noqa: E402


def make_spec(name="tiny", host_name="h1"):
    return {
        "version": 1,
        "name": name,
        "switches": [{"name": "s1", "dpid": 1, "x": 0, "y": 0}],
        "hosts": [{"name": host_name, "ip": "10.0.0.1/24",
                   "mac": "00:00:00:00:00:01", "x": 10, "y": 10}],
        "links": [{"a": "s1", "b": host_name, "port_a": 1, "port_b": 1,
                   "bw": 100.0, "delay_ms": 2.0, "loss": 0.001}],
    }


class FakeProc:
    def poll(self):
        return 0

    def wait(self, timeout=None):
        return 0

    def terminate(self):
        pass

    def kill(self):
        pass


class FakeHost:
    def __init__(self, spec_host):
        self.name = spec_host["name"]
        self._ip = spec_host["ip"]
        self._mac = spec_host["mac"]

    def IP(self):
        return self._ip

    def MAC(self):
        return self._mac

    def popen(self, *args, **kwargs):
        return FakeProc()


class FakeNet:
    def __init__(self, spec):
        self.spec = spec
        self.hosts = [FakeHost(h) for h in spec["hosts"]]
        self.links = []
        self.stopped = False
        self.started = False

    def stop(self):
        self.stopped = True

    def start(self):
        self.started = True


def wait_job(job, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        snap = job.snapshot()
        if snap["status"] != "running":
            return snap
        time.sleep(0.02)
    raise AssertionError("重建任务超时：%r" % job.snapshot())


class BuildTopologyTest(unittest.TestCase):
    def test_ports_dpid_and_tclink_params(self):
        spec = mininet_agent.normalize_spec(make_spec())
        topo = mininet_agent.build_topology(spec)

        switch_info = topo.nodeInfo("s1")
        self.assertEqual(switch_info["dpid"], "1")
        host_info = topo.nodeInfo("h1")
        self.assertEqual(host_info["ip"], "10.0.0.1/24")
        self.assertEqual(host_info["mac"], "00:00:00:00:00:01")

        edges = list(topo.g.edges(keys=True, data=True))
        self.assertEqual(len(edges), 1)
        _, _, _, data = edges[0]
        self.assertEqual(data["port1"], 1)
        self.assertEqual(data["port2"], 1)
        self.assertEqual(data["bw"], 100.0)
        self.assertEqual(data["delay"], "2.0ms")
        self.assertAlmostEqual(data["loss"], 0.1)  # 0.001 * 100
        self.assertEqual(data["cls"].__name__, "TCLink")


class RefreshPortsTest(unittest.TestCase):
    def test_reads_ports_from_node_ports(self):
        class FakeNode:
            def __init__(self, name):
                self.name = name
                self.ports = {}

        class FakeIntf:
            def __init__(self, node):
                self.node = node

        class FakeLink:
            def __init__(self, intf1, intf2):
                self.intf1 = intf1
                self.intf2 = intf2

        spec = mininet_agent.normalize_spec(make_spec())
        s1, h1 = FakeNode("s1"), FakeNode("h1")
        intf_s1, intf_h1 = FakeIntf(s1), FakeIntf(h1)
        s1.ports[intf_s1] = 7
        h1.ports[intf_h1] = 1

        net = FakeNet(spec)
        net.links = [FakeLink(intf_s1, intf_h1)]

        refreshed = mininet_agent.refresh_ports_from_net(net, spec)
        self.assertEqual(refreshed["links"][0]["port_a"], 7)
        self.assertEqual(refreshed["links"][0]["port_b"], 1)

    def test_intf_without_node_ports_falls_back(self):
        class FakeNode:
            name = "s1"

        class FakeIntf:
            node = FakeNode()
            port = 3

        self.assertEqual(mininet_agent._intf_port(FakeIntf()), 3)


class RebuildStateMachineTest(unittest.TestCase):
    def setUp(self):
        self.spec = mininet_agent.normalize_spec(make_spec("base", "h1"))
        self.net = FakeNet(self.spec)
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [
            mock.patch.object(mininet_agent, "LAST_GOOD_SPEC",
                              os.path.join(self.tmp.name, "last-good.json")),
            mock.patch.object(mininet_agent, "CURRENT_SPEC",
                              os.path.join(self.tmp.name, "current.json")),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        self.tmp.cleanup()

    def make_agent(self, **kwargs):
        kwargs.setdefault("ryu_rest", "")
        kwargs.setdefault("allow_rebuild", True)
        return Agent(self.net, spec=self.spec, baseline_spec=self.spec, **kwargs)

    def test_rejects_invalid_spec(self):
        agent = self.make_agent()
        with self.assertRaises(mininet_agent.ApiError) as ctx:
            agent.start_rebuild({"switches": [], "hosts": [], "links": []})
        self.assertEqual(ctx.exception.code, 422)
        self.assertFalse(agent.rebuilding)

    def test_rejects_when_cli_mode(self):
        agent = self.make_agent(allow_rebuild=False)
        with self.assertRaises(mininet_agent.ApiError) as ctx:
            agent.start_rebuild(self.spec)
        self.assertEqual(ctx.exception.code, 409)

    def test_success_updates_hosts_and_spec(self):
        new_spec = mininet_agent.normalize_spec(make_spec("next", "h9"))
        new_net = FakeNet(new_spec)
        agent = self.make_agent()
        with mock.patch.object(mininet_agent, "build_network",
                               return_value=new_net):
            job = agent.start_rebuild(new_spec)
            snap = wait_job(job)
        self.assertEqual(snap["status"], "done")
        self.assertTrue(snap["ok"])
        self.assertTrue(self.net.stopped)
        self.assertTrue(new_net.started)
        self.assertIs(agent.net, new_net)
        self.assertEqual(agent.spec["name"], "next")
        self.assertEqual(list(agent.hosts), ["h9"])
        self.assertFalse(agent.rebuilding)
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "last-good.json")))
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "current.json")))

    def test_failure_rolls_back(self):
        bad_spec = mininet_agent.normalize_spec(make_spec("bad", "h2"))
        good_net = FakeNet(self.spec)
        calls = {"n": 0}

        def fake_build(spec, ip, port):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("模拟构建失败")
            return good_net

        agent = self.make_agent()
        with mock.patch.object(mininet_agent, "build_network",
                               side_effect=fake_build):
            job = agent.start_rebuild(bad_spec)
            snap = wait_job(job)

        self.assertEqual(snap["status"], "failed")
        self.assertFalse(snap["ok"])
        self.assertTrue(snap["rolled_back"])
        self.assertIn("模拟构建失败", snap["error"])
        self.assertIs(agent.net, good_net)
        self.assertEqual(agent.spec["name"], "base")
        self.assertFalse(agent.rebuilding)

    def test_rebuild_rejects_new_jobs(self):
        new_spec = mininet_agent.normalize_spec(make_spec("next", "h9"))
        gate = threading.Event()
        new_net = FakeNet(new_spec)

        def fake_build(spec, ip, port):
            gate.wait(3)
            return new_net

        agent = self.make_agent()
        with mock.patch.object(mininet_agent, "build_network",
                               side_effect=fake_build):
            job = agent.start_rebuild(new_spec)
            deadline = time.time() + 2
            while not agent.rebuilding and time.time() < deadline:
                time.sleep(0.01)
            with self.assertRaises(mininet_agent.ApiError) as ctx:
                agent.start_job("h1", "h1")
            self.assertEqual(ctx.exception.code, 409)
            with self.assertRaises(mininet_agent.ApiError) as ctx2:
                agent.start_rebuild(new_spec)
            self.assertEqual(ctx2.exception.code, 409)
            gate.set()
            wait_job(job)
        self.assertFalse(agent.rebuilding)

    def test_reset_uses_baseline(self):
        baseline = self.spec
        new_spec = mininet_agent.normalize_spec(make_spec("next", "h9"))
        nets = [FakeNet(new_spec), FakeNet(baseline)]

        agent = self.make_agent()
        with mock.patch.object(mininet_agent, "build_network",
                               side_effect=lambda *a, **k: nets.pop(0)):
            wait_job(agent.start_rebuild(new_spec))
            self.assertEqual(agent.spec["name"], "next")
            job = agent.start_reset()
            snap = wait_job(job)
        self.assertEqual(snap["status"], "done")
        self.assertEqual(agent.spec["name"], "base")
        self.assertEqual(list(agent.hosts), ["h1"])


class AgentHttpTest(unittest.TestCase):
    def setUp(self):
        self.spec = mininet_agent.normalize_spec(make_spec())
        self.net = FakeNet(self.spec)
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = [
            mock.patch.object(mininet_agent, "LAST_GOOD_SPEC",
                              os.path.join(self.tmp.name, "last-good.json")),
            mock.patch.object(mininet_agent, "CURRENT_SPEC",
                              os.path.join(self.tmp.name, "current.json")),
        ]
        for patch in self.saved:
            patch.start()
        self.agent = Agent(self.net, spec=self.spec, baseline_spec=self.spec,
                           ryu_rest="", allow_rebuild=True)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.agent = self.agent
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.agent.stop_all()
        for patch in self.saved:
            patch.stop()
        self.tmp.cleanup()

    def request(self, method, path, payload=None):
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data,
                                     headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_health_reports_version_and_spec(self):
        status, data = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(data["version"], "1.6")
        self.assertEqual(data["spec"], "tiny")
        self.assertFalse(data["rebuilding"])
        self.assertIn("p3_traffic", data)
        self.assertFalse(data["p3_traffic"]["running"])
        self.assertEqual(data["p3_traffic"]["active_flows"], 0)

    def test_get_spec(self):
        status, data = self.request("GET", "/spec")
        self.assertEqual(status, 200)
        self.assertEqual(data["spec"]["name"], "tiny")

    def test_apply_job_flow(self):
        new_spec = mininet_agent.normalize_spec(make_spec("next", "h9"))
        new_net = FakeNet(new_spec)
        with mock.patch.object(mininet_agent, "build_network",
                               return_value=new_net):
            status, data = self.request("POST", "/topology/apply",
                                        {"spec": new_spec})
            self.assertEqual(status, 202)
            job_id = data["job_id"]
            deadline = time.time() + 5
            snap = None
            while time.time() < deadline:
                code, snap = self.request("GET", "/topology/apply/" + job_id)
                self.assertEqual(code, 200)
                if snap["status"] != "running":
                    break
                time.sleep(0.02)
        self.assertEqual(snap["status"], "done")
        self.assertEqual(snap["spec"]["name"], "next")
        code, hosts = self.request("GET", "/hosts")
        self.assertEqual(code, 200)
        self.assertEqual([h["name"] for h in hosts["hosts"]], ["h9"])

    def test_apply_invalid_spec_is_422(self):
        status, data = self.request("POST", "/topology/apply",
                                    {"spec": {"switches": [], "hosts": [],
                                              "links": []}})
        self.assertEqual(status, 422)

    def test_apply_without_spec_is_400(self):
        status, data = self.request("POST", "/topology/apply", {})
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
