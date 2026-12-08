#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T23：P3 流量引擎迁移与 agent 嵌入。"""
import ast
import json
import os
import socket
import unittest
from pathlib import Path

from backend.p3_traffic import config as p3config
from backend.p3_traffic.engine import EngineError, TrafficEngine
from backend.p3_traffic.process_manager import ProcessManager
from mininet_agent import Agent
from topology_spec import normalize_spec

ROOT = Path(__file__).resolve().parents[1]
P3_DIR = ROOT / "backend" / "p3_traffic"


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
    def __init__(self, name, ip):
        self.name = name
        self._ip = ip

    def IP(self):
        return self._ip

    def MAC(self):
        return "00:00:00:00:00:0%s" % self.name[1:]

    def popen(self, *args, **kwargs):
        return FakeProc()


class FakeNet:
    def __init__(self, names=("h1", "h2", "h3", "h4")):
        self.hosts = [FakeHost(n, "10.0.0.%s/24" % n[1:]) for n in names]
        self.stopped = False
        self.ping_loss = 0.0

    def stop(self):
        self.stopped = True

    def get(self, name):
        for host in self.hosts:
            if host.name == name:
                return host
        return None

    def ping(self, hosts, timeout=None):
        return self.ping_loss


def free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class PortabilityTest(unittest.TestCase):
    def test_no_mininet_or_ryu_imports(self):
        forbidden = ("mininet", "ryu")
        for path in sorted(P3_DIR.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            names = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names.extend(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names.append(node.module)
            for name in names:
                self.assertFalse(
                    name.startswith(forbidden) or
                    name.startswith("traffic."),
                    "%s imports %s" % (path.name, name))

    def test_slim_config_paths_and_profile(self):
        self.assertEqual(p3config.DEFAULT_PROFILE, "small")
        self.assertIn("small", p3config.PROFILE_NAMES)
        self.assertEqual(p3config.get_profile("small")["link_capacity_mbps"], 10)
        self.assertTrue(p3config.LOGS_DIR.endswith("results/logs"))
        self.assertTrue(p3config.TRACES_DIR.endswith("results/traces"))
        self.assertEqual(p3config.ENGINE_HOST, "127.0.0.1")

    def test_engine_requires_hosts(self):
        engine = TrafficEngine(
            {}, process_manager=ProcessManager(register_atexit=False))
        with self.assertRaises(EngineError) as ctx:
            engine.prepare({})
        self.assertEqual(ctx.exception.code, "no_hosts")
        self.assertEqual(ctx.exception.status, 400)

    def test_engine_readiness_callback_blocks_start(self):
        engine = TrafficEngine(
            {"h1": object()},
            process_manager=ProcessManager(register_atexit=False))
        engine.set_readiness(lambda: (False, "拓扑不满足 P3 要求"))
        with self.assertRaises(EngineError) as ctx:
            engine.prepare({"profile": "small"})
        self.assertEqual(ctx.exception.code, "p3_not_ready")
        self.assertEqual(ctx.exception.status, 409)
        engine.set_readiness(lambda: (True, "ok"))
        cfg, trace = engine.prepare({"profile": "small"})
        self.assertEqual(cfg["profile"], "small")
        self.assertIsNone(trace)
        engine.stop()

    def test_trace_duration_uint16_guard(self):
        engine = TrafficEngine(
            {"h1": object(), "h2": object()},
            process_manager=ProcessManager(register_atexit=False))
        bad = {"profile": "small", "trace": {"flows": [{
            "id": "bad", "t": 0, "src": "h1", "dst": "h2",
            "rate_mbps": 5, "duration_s": 65531}]}}
        with self.assertRaises(EngineError) as ctx:
            engine.prepare(bad)
        self.assertEqual(ctx.exception.code, "invalid_trace")
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("65530", ctx.exception.message)
        self.assertFalse(engine.status()["running"])

        good = {"profile": "small", "trace": {"flows": [{
            "id": "ok", "t": 0, "src": "h1", "dst": "h2",
            "rate_mbps": 5, "duration_s": 65530}]}}
        cfg, trace = engine.prepare(good)
        self.assertEqual(cfg["profile"], "small")
        self.assertEqual(len(trace), 1)
        engine.stop()

    def test_replace_hosts_idle_and_busy(self):
        engine = TrafficEngine(
            {"h1": object()},
            process_manager=ProcessManager(register_atexit=False))
        result = engine.replace_hosts({"h2": object()})
        self.assertEqual(result["hosts"], ["h2"])
        engine._running = True
        with self.assertRaises(EngineError) as ctx:
            engine.replace_hosts({})
        self.assertEqual(ctx.exception.code, "engine_busy")
        self.assertEqual(ctx.exception.status, 409)
        engine._running = False
        self.assertEqual(engine.status()["active_flows"], 0)


class AgentEmbeddingTest(unittest.TestCase):
    def make_agent(self, supported=("h1", "h2", "h3", "h4")):
        agent = Agent(FakeNet(), spec={"name": "tiny"},
                      p3_supported_hosts=supported, p3_engine_port=0)
        self.addCleanup(agent.close)
        return agent

    def test_p3_hosts_filters_supported(self):
        agent = self.make_agent(supported=("h1", "h4"))
        hosts = agent.p3_hosts()
        self.assertEqual(sorted(hosts), ["h1", "h4"])
        self.assertTrue(callable(hosts["h1"].popen))
        self.assertEqual(hosts["h1"].ip, "10.0.0.1/24")

    def test_health_without_engine(self):
        agent = self.make_agent()
        health = agent.health()
        block = health["p3_traffic"]
        self.assertFalse(block["running"])
        self.assertFalse(block["ready"])
        self.assertEqual(block["active_flows"], 0)
        self.assertIn("尚未启用", block["reason"])
        self.assertEqual(health["jobs_active"], 0)

    def test_engine_start_and_shutdown(self):
        agent = self.make_agent()
        port = free_port()
        ok = agent.start_p3_engine("http://127.0.0.1:8080", port)
        self.assertTrue(ok, agent.p3_reason)
        block = agent.health()["p3_traffic"]
        self.assertTrue(block["ready"], block["reason"])
        self.assertFalse(block["running"])
        self.assertEqual(block["active_flows"], 0)
        self.assertEqual(block["engine_url"], "http://127.0.0.1:%d" % port)
        agent.shutdown_p3_engine()
        self.assertIsNone(agent.p3_engine)
        self.assertFalse(agent.health()["p3_traffic"]["ready"])

    def test_engine_stop_on_rebuild_failure_paths(self):
        agent = self.make_agent()
        agent.p3_engine = None
        agent.stop_p3_engine_flows()   # 无引擎时为无害 no-op
        agent.clear_p3_hosts("测试")
        self.assertFalse(agent.p3_ready)
        self.assertEqual(agent.p3_reason, "测试")

    def test_p3_ready_gate_success(self):
        agent = self.make_agent()
        spec = {"switches": [{"name": "s1"}, {"name": "s2"}]}
        replies = {
            "/api/health": {"topology": {"ready": True, "switches": 2}},
            "/api/algo/status": {"default_flows_installed": 8},
        }
        agent._p3_get = lambda path, timeout=2: replies[path]
        ok, reason = agent._wait_for_p3_ready(spec, None, timeout=2)
        self.assertTrue(ok, reason)
        self.assertIn("8/8", reason)

    def test_p3_ready_gate_timeout(self):
        agent = self.make_agent()
        spec = {"switches": [{"name": "s1"}, {"name": "s2"}]}
        replies = {
            "/api/health": {"topology": {"ready": True, "switches": 2}},
            "/api/algo/status": {"default_flows_installed": 3},
        }
        agent._p3_get = lambda path, timeout=2: replies[path]
        ok, reason = agent._wait_for_p3_ready(spec, None, timeout=0.3)
        self.assertFalse(ok)
        self.assertIn("default_flows=3/8", reason)

    def p3_spec(self):
        return normalize_spec({
            "version": 1, "name": "p3safe",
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
                {"name": "h4", "ip": "10.0.0.4/24",
                 "mac": "00:00:00:00:00:04"},
            ],
            "links": [
                {"a": "s1", "b": "s2", "bw": 10},
                {"a": "s2", "b": "s3", "bw": 10},
                {"a": "s3", "b": "s4", "bw": 10},
                {"a": "h1", "b": "s1", "bw": 10},
                {"a": "h2", "b": "s2", "bw": 10},
                {"a": "h3", "b": "s3", "bw": 10},
                {"a": "h4", "b": "s4", "bw": 10},
            ],
        })

    def fake_engine(self):
        class Eng:
            def status(self):
                return {"running": False, "active_flows": 0}
        return Eng()

    def test_validate_p3_success(self):
        agent = self.make_agent()
        agent.p3_engine = self.fake_engine()
        agent._p3_get = lambda path, timeout=2: (
            {"topology": {"ready": True, "switches": 4}}
            if path == "/api/health"
            else {"default_flows_installed": 16})
        result = agent.validate_p3(self.p3_spec())
        self.assertTrue(result["p3_ready"], result["reason"])
        self.assertTrue(all(v["ok"] for v in result["checks"].values()))
        self.assertEqual(agent.p3_expected_flows, 16)
        self.assertTrue(agent.health()["p3_traffic"]["p3_ready"])

    def test_validate_p3_rejects_bad_bw_and_mac_and_ping(self):
        agent = self.make_agent()
        agent.p3_engine = self.fake_engine()
        agent._p3_get = lambda path, timeout=2: (
            {"topology": {"ready": True, "switches": 4}}
            if path == "/api/health"
            else {"default_flows_installed": 16})
        spec = self.p3_spec()
        spec["links"][0]["bw"] = 100
        result = agent.validate_p3(spec)
        self.assertFalse(result["p3_ready"])
        self.assertIn("10 Mbps", result["reason"])

        spec = self.p3_spec()
        spec["hosts"][0]["mac"] = "00:00:00:00:00:99"
        result = agent.validate_p3(spec)
        self.assertFalse(result["p3_ready"])
        self.assertIn("MAC", result["reason"])

        agent = self.make_agent()
        agent.p3_engine = self.fake_engine()
        agent._p3_get = lambda path, timeout=2: (
            {"topology": {"ready": True, "switches": 4}}
            if path == "/api/health"
            else {"default_flows_installed": 16})
        agent.net.ping_loss = 100.0
        result = agent.validate_p3(self.p3_spec())
        self.assertFalse(result["p3_ready"])
        self.assertIn("丢包", result["reason"])

    def test_warm_p3_pair_retries(self):
        agent = self.make_agent()

        class Net:
            def __init__(self):
                self.calls = 0

            def get(self, name):
                return name

            def ping(self, hosts):
                self.calls += 1
                return 0.0 if self.calls >= 2 else 100.0

        net = Net()
        self.assertTrue(agent._warm_p3_pair(net, None, attempts=3))
        self.assertEqual(net.calls, 2)


if __name__ == "__main__":
    unittest.main()
