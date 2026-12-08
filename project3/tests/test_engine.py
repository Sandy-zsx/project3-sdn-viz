# -*- coding: utf-8 -*-
"""M4 流量引擎：进程回收、采样、生命周期、控制端与 Ryu 代理。"""

from __future__ import annotations

import json
import logging
import random
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request

import config
from ryu_app.project3_controller import Project3RestController
from tests.fakes import FakeReq, resp_json
from traffic import control_server
from traffic.engine import (EngineError, FlowLifecycle, HttpRouteClient,
                            RouteClientError, TrafficEngine, UdpPortPool,
                            choose_hosts, sample_duration,
                            sample_interarrival, sample_rate)
from traffic.process_manager import ProcessManager

HOSTS = ("h1", "h2", "h3", "h4")


def http_json(base, method, path, body=None, timeout=3.0):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class FakeClock(object):
    def __init__(self, start=1000.0):
        self.now = float(start)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += float(seconds)


class FakePopen(object):
    def __init__(self, cmd):
        self.cmd = list(cmd)
        self.pid = 4242
        self.returncode = None
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


class FakeHost(object):
    def __init__(self, name, events, ip):
        self.name = name
        self.events = events
        self.ip = ip
        self.popens = []

    def popen(self, cmd, **kwargs):
        assert kwargs.get("stdout") is not None, "必须重定向日志，避免 PIPE 写满"
        self.events.append(("popen", self.name, list(cmd)))
        popen = FakePopen(cmd)
        self.popens.append(popen)
        return popen


class FakeRouteClient(object):
    def __init__(self, events, fail=False):
        self.events = events
        self.fail = fail
        self.deleted = []

    def route(self, flow_id, src, dst, rate_mbps, duration_s, udp_dst=None):
        self.events.append(("route", flow_id, src, dst, udp_dst))
        if self.fail:
            raise RouteClientError("no_path", "测试注入的选路失败", 404)
        return {
            "ok": True,
            "flow_id": flow_id,
            "udp_dst": udp_dst,
            "strategy": "spf",
            "switch_path": ["s1", "s2", "s5"],
            "path": ["h1", "s1", "s2", "s5", "h4"],
            "compute_ms": 1.2,
            "cookie": "0x3b000001",
        }

    def delete(self, flow_id):
        self.events.append(("delete", flow_id))
        self.deleted.append(flow_id)
        return True


class FlakyRouteClient(FakeRouteClient):
    def __init__(self, events, failures=2):
        super(FlakyRouteClient, self).__init__(events)
        self.failures = failures
        self.calls = 0

    def route(self, flow_id, src, dst, rate_mbps, duration_s, udp_dst=None):
        self.calls += 1
        if self.calls <= self.failures:
            raise RouteClientError("topology_not_ready",
                                   "拓扑尚未静默", 503)
        return super(FlakyRouteClient, self).route(
            flow_id, src, dst, rate_mbps, duration_s, udp_dst=udp_dst)


def make_engine(events=None, route=None, clock=None, log_dir=None,
                **kwargs):
    events = events if events is not None else []
    hosts = {
        name: FakeHost(name, events, "10.0.0.%d" % (i + 1))
        for i, name in enumerate(HOSTS)
    }
    route = route or FakeRouteClient(events)
    engine = TrafficEngine(
        hosts, route_client=route, logger=logging.getLogger("p3.test.engine"),
        clock=clock or FakeClock(), sleeper=lambda seconds: None,
        log_dir=log_dir or tempfile.mkdtemp(prefix="p3-flow-"), **kwargs)
    engine.prepare({"profile": "small", "seed": 7,
                    "startup_grace_s": 0})
    return engine, hosts, route, events


# --------------------------------------------------------------------------
# M4-01 进程管理
# --------------------------------------------------------------------------
class TestProcessManager(unittest.TestCase):
    def test_register_and_stop_reaps_process(self):
        manager = ProcessManager(terminate_timeout_s=0.5,
                                 register_atexit=False)
        popen = subprocess.Popen(["sleep", "5"])
        manager.register("f00001", "client", popen)
        self.assertEqual(manager.active_count(), 1)
        self.assertEqual(manager.stop_flow("f00001"), 1)
        self.assertIsNotNone(popen.poll())
        self.assertEqual(popen.returncode, -15)
        self.assertEqual(manager.active_count(), 0)

    def test_poll_all_reaps_exited_process(self):
        manager = ProcessManager(terminate_timeout_s=0.5,
                                 register_atexit=False)
        popen = subprocess.Popen(["sleep", "0.05"])
        manager.register("f00002", "client", popen)
        deadline = time.time() + 3.0
        finished = []
        while time.time() < deadline and not finished:
            finished = manager.poll_all()
            time.sleep(0.02)
        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0].flow_id, "f00002")
        self.assertEqual(manager.active_count(), 0)
        self.assertIsNotNone(popen.poll())

    def test_stop_many_is_parallel_and_fast(self):
        """20 个进程必须并发 TERM；逐条 wait(3s) 会让 stop 超过代理超时。"""
        manager = ProcessManager(terminate_timeout_s=3.0,
                                 register_atexit=False)
        for index in range(20):
            manager.register(
                "f%05d" % index, "client",
                subprocess.Popen(["sleep", "5"]))
        started = time.monotonic()
        self.assertEqual(manager.stop_all("parallel"), 20)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 2.0, "20 个进程清理耗时 %.2fs" % elapsed)
        self.assertEqual(manager.active_count(), 0)

    def test_stop_all_is_idempotent(self):
        manager = ProcessManager(terminate_timeout_s=0.5,
                                 register_atexit=False)
        manager.register("f00003", "server",
                         subprocess.Popen(["sleep", "5"]))
        manager.register("f00003", "client",
                         subprocess.Popen(["sleep", "5"]))
        self.assertEqual(manager.stop_all("test"), 2)
        self.assertEqual(manager.stop_all("test-again"), 0)
        self.assertEqual(manager.active_count(), 0)


# --------------------------------------------------------------------------
# M4-02 采样 / 端口 / 并发上限
# --------------------------------------------------------------------------
class TestSampling(unittest.TestCase):
    def test_poisson_and_exponential_means(self):
        rng = random.Random(config.SEED)
        interarrivals = [sample_interarrival(rng, 2.0) for _ in range(1000)]
        durations = [sample_duration(rng, 10.0) for _ in range(1000)]
        mean_inter = sum(interarrivals) / len(interarrivals)
        mean_duration = sum(durations) / len(durations)
        self.assertAlmostEqual(mean_inter, 2.0, delta=2.0 * 0.15)
        self.assertAlmostEqual(mean_duration, 10.0, delta=10.0 * 0.15)

    def test_rate_bounds_and_distinct_hosts(self):
        rng = random.Random(config.SEED)
        for _ in range(1000):
            rate = sample_rate(rng, (1.0, 10.0))
            self.assertGreaterEqual(rate, 1.0)
            self.assertLessEqual(rate, 10.0)
            src, dst = choose_hosts(rng, HOSTS)
            self.assertNotEqual(src, dst)
            self.assertIn(src, HOSTS)
            self.assertIn(dst, HOSTS)

    def test_port_pool_unique_and_exhausts(self):
        pool = UdpPortPool(5001, 5003)
        ports = [pool.acquire() for _ in range(3)]
        self.assertEqual(len(set(ports)), 3)
        with self.assertRaises(EngineError):
            pool.acquire()
        for port in ports:
            pool.release(port)
        self.assertEqual(pool.in_use, 0)
        self.assertEqual(pool.acquire(), 5001)


# --------------------------------------------------------------------------
# M4-03 生命周期
# --------------------------------------------------------------------------
class TestFlowLifecycle(unittest.TestCase):
    def test_route_server_client_order_and_deadline_cleanup(self):
        clock = FakeClock()
        log_dir = tempfile.mkdtemp(prefix="p3-lifecycle-")
        engine, hosts, route, events = make_engine(clock=clock,
                                                   log_dir=log_dir)
        event_types = [event[0] for event in events if event[0] != "popen"]
        self.assertEqual(event_types, [])
        record = engine.launch_flow("h1", "h4", 5.0, 10.0,
                                    flow_id="f00001")
        self.assertIsNotNone(record)
        self.assertEqual(record["udp_dst"], 5001)
        self.assertEqual([e[0] for e in events],
                         ["route", "popen", "popen"])
        self.assertEqual(events[1][1], "h4", "先起目的端 iperf -s")
        self.assertEqual(events[2][1], "h1", "再起源端 iperf -c")
        self.assertIn("-s", events[1][2])
        self.assertIn("-c", events[2][2])
        self.assertIn("10.0.0.4", events[2][2])
        self.assertEqual(engine.status()["active_flows"], 1)
        self.assertEqual(engine.status()["ports_in_use"], 1)

        clock.advance(10.1)
        cleaned = engine.check_flows()
        self.assertEqual(cleaned, ["f00001"])
        self.assertEqual(engine.status()["active_flows"], 0)
        self.assertEqual(engine.status()["ports_in_use"], 0)
        self.assertEqual(route.deleted, ["f00001"])
        for popen in hosts["h1"].popens + hosts["h4"].popens:
            self.assertTrue(popen.terminated or popen.killed)

    def test_log_format_matches_requirement(self):
        clock = FakeClock()
        engine, _hosts, _route, _events = make_engine(clock=clock)
        with self.assertLogs("p3.test.engine", level="INFO") as captured:
            engine.launch_flow("h1", "h4", 5.0, 10.0, flow_id="f00002")
        joined = "\n".join(captured.output)
        self.assertIn(
            "[Traffic] Flow h1->h4 (5Mbps) routed via [SPF] "
            "path: s1->s2->s5, Time: 1.2ms", joined)

    def test_client_early_exit_cleans_up(self):
        clock = FakeClock()
        engine, hosts, route, _events = make_engine(clock=clock)
        engine.launch_flow("h1", "h4", 5.0, 10.0, flow_id="f00003")
        engine._active["f00003"]["client"].returncode = 0
        self.assertEqual(engine.check_flows(), ["f00003"])
        self.assertEqual(route.deleted, ["f00003"])
        self.assertEqual(engine.status()["active_flows"], 0)

    def test_route_failure_releases_port(self):
        events = []
        clock = FakeClock()
        engine, _hosts, _route, _events = make_engine(
            events=events, route=FakeRouteClient(events, fail=True),
            clock=clock)
        self.assertIsNone(engine.launch_flow("h1", "h4", 5.0, 10.0,
                                             flow_id="f00004"))
        self.assertEqual(engine.status()["active_flows"], 0)
        self.assertEqual(engine.status()["ports_in_use"], 0)
        self.assertTrue(engine.status()["errors"])

    def test_concurrency_cap_skips_new_flow(self):
        clock = FakeClock()
        engine, _hosts, _route, _events = make_engine(clock=clock)
        engine._config["max_concurrent_flows"] = 1
        self.assertIsNotNone(
            engine.launch_flow("h1", "h4", 5.0, 10.0, flow_id="f00005"))
        self.assertIsNone(
            engine.launch_flow("h2", "h3", 5.0, 10.0, flow_id="f00006"))
        status = engine.status()
        self.assertEqual(status["active_flows"], 1)
        self.assertEqual(status["skipped"], 1)

    def test_transient_503_is_retried(self):
        events = []
        clock = FakeClock()
        flaky = FlakyRouteClient(events, failures=2)
        engine, _hosts, _route, _events = make_engine(
            events=events, route=flaky, clock=clock)
        record = engine.launch_flow("h1", "h4", 5.0, 10.0,
                                    flow_id="f00020")
        self.assertIsNotNone(record)
        self.assertEqual(flaky.calls, 3)
        engine.stop()

    def test_same_t_trace_launches_in_parallel(self):
        clock = FakeClock()
        engine, _hosts, _route, _events = make_engine(clock=clock)
        engine._trace = [
            {"id": "p%03d" % index, "t": 0.0, "src": "h1",
             "dst": "h4", "rate_mbps": 2.0, "duration_s": 10.0}
            for index in range(20)
        ]
        engine._replay_trace()
        self.assertEqual(len(engine._active), 20)
        self.assertEqual(engine._starting, 0)
        engine.stop()

    def test_engine_stop_cleans_active_flows(self):
        clock = FakeClock()
        engine, _hosts, route, _events = make_engine(clock=clock)
        engine.launch_flow("h1", "h4", 5.0, 10.0, flow_id="f00007")
        summary = engine.stop()
        self.assertEqual(summary["stopped_flows"], 1)
        self.assertEqual(summary["active_flows"], 0)
        self.assertEqual(route.deleted, ["f00007"])
        self.assertFalse(engine.status()["running"])

    def test_trace_validation_and_order(self):
        events = []
        engine, _hosts, _route, _events = make_engine(events=events)
        trace = [
            {"t": 0, "src": "h1", "dst": "h4", "rate_mbps": 5,
             "duration_s": 3, "id": "f00010"},
        ]
        self.assertEqual(len(engine._load_trace({"flows": trace})), 1)
        with self.assertRaises(EngineError):
            engine._load_trace({"flows": [
                {"t": 2, "src": "h1", "dst": "h4", "rate_mbps": 5,
                 "duration_s": 3, "id": "a"},
                {"t": 1, "src": "h2", "dst": "h3", "rate_mbps": 5,
                 "duration_s": 3, "id": "b"},
            ]})
        with self.assertRaises(EngineError):
            engine._load_trace({"flows": [
                {"t": 0, "src": "h9", "dst": "h4", "rate_mbps": 5,
                 "duration_s": 3},
            ]})


# --------------------------------------------------------------------------
# M4-04 控制端
# --------------------------------------------------------------------------
class FakeEngine(object):
    logger = logging.getLogger("p3.test.control")

    def __init__(self):
        self.running = False
        self.options = None

    def start(self, options):
        if self.running:
            raise EngineError("engine_already_running",
                              "流量引擎已在运行；先 POST /stop", 409)
        self.running = True
        self.options = options
        return {"started": True, "config": {"profile": "small"}}

    def stop(self):
        was_running = self.running
        self.running = False
        return {"stopped_flows": 0, "killed": 0,
                "was_running": was_running}

    def status(self):
        return {"ok": True, "running": self.running, "active_flows": 0}


class TestControlServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = FakeEngine()
        cls.server, cls.thread = control_server.start_in_thread(
            cls.engine, host="127.0.0.1", port=0)
        host, port = cls.server.server_address[:2]
        cls.base = "http://%s:%d" % (host, port)

    @classmethod
    def tearDownClass(cls):
        control_server.shutdown(cls.server, cls.thread)

    def test_status_and_health(self):
        status, body = http_json(self.base, "GET", "/status")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertIn("running", body)
        status, body = http_json(self.base, "GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

    def test_start_stop_and_duplicate_start(self):
        status, body = http_json(self.base, "POST", "/start",
                                 {"profile": "small"})
        self.assertEqual(status, 200)
        self.assertTrue(body["started"])
        self.assertEqual(body["config"]["profile"], "small")
        self.assertEqual(self.engine.options, {"profile": "small"})

        status, body = http_json(self.base, "POST", "/start", {})
        self.assertEqual(status, 409)
        self.assertEqual(body["error"], "engine_already_running")

        status, body = http_json(self.base, "POST", "/stop", {})
        self.assertEqual(status, 200)
        self.assertTrue(body["was_running"])
        self.assertFalse(self.engine.running)

    def test_unknown_path_and_bad_json(self):
        status, body = http_json(self.base, "GET", "/nope")
        self.assertEqual(status, 404)
        self.assertEqual(body["error"], "not_found")

        request = urllib.request.Request(
            self.base + "/start", data=b"{bad",
            headers={"Content-Type": "application/json"}, method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=3.0)
        self.assertEqual(ctx.exception.code, 400)
        body = json.loads(ctx.exception.read().decode("utf-8"))
        self.assertEqual(body["error"], "invalid_json")


class TestControlServerWithRealEngine(unittest.TestCase):
    """控制端不是只对假引擎生效；用真实 TrafficEngine 再走一遍 HTTP。"""

    def test_start_status_duplicate_stop(self):
        events = []
        hosts = {
            name: FakeHost(name, events, "10.0.0.%d" % (i + 1))
            for i, name in enumerate(HOSTS)
        }
        route = FakeRouteClient(events)
        engine = TrafficEngine(
            hosts, route_client=route,
            logger=logging.getLogger("p3.test.control-real"),
            log_dir=tempfile.mkdtemp(prefix="p3-http-"))
        server, thread = control_server.start_in_thread(
            engine, host="127.0.0.1", port=0)
        host, port = server.server_address[:2]
        base = "http://%s:%d" % (host, port)
        try:
            status, body = http_json(base, "POST", "/start", {
                "profile": "small", "seed": 1,
                "mean_interarrival_s": 1000, "startup_grace_s": 0})
            self.assertEqual(status, 200, body)
            self.assertTrue(body["started"])
            status, body = http_json(base, "POST", "/start", {})
            self.assertEqual(status, 409)
            status, body = http_json(base, "GET", "/status")
            self.assertTrue(body["running"])
            self.assertEqual(body["active_flows"], 0)
            status, body = http_json(base, "POST", "/stop", {})
            self.assertEqual(status, 200)
            self.assertTrue(body["was_running"])
            status, body = http_json(base, "GET", "/status")
            self.assertFalse(body["running"])
            self.assertFalse(body["stopping"])
        finally:
            control_server.shutdown(server, thread)
            engine.stop()


# --------------------------------------------------------------------------
# M4-06 Ryu -> 引擎代理
# --------------------------------------------------------------------------
class TestTrafficProxy(unittest.TestCase):
    def setUp(self):
        self.engine = FakeEngine()
        self.server, self.thread = control_server.start_in_thread(
            self.engine, host="127.0.0.1", port=0)
        host, port = self.server.server_address[:2]
        self.base = "http://%s:%d" % (host, port)
        self._saved_base = config.ENGINE_BASE
        config.ENGINE_BASE = self.base
        self.ctl = Project3RestController.__new__(Project3RestController)
        self.ctl.p3 = None

    def tearDown(self):
        config.ENGINE_BASE = self._saved_base
        control_server.shutdown(self.server, self.thread)

    def test_proxy_start_status_stop(self):
        status, body = resp_json(self.ctl.post_traffic_start(
            FakeReq({"profile": "small"})))
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

        status, body = resp_json(self.ctl.get_traffic_status(FakeReq()))
        self.assertEqual(status, 200)
        self.assertTrue(body["running"])

        status, body = resp_json(self.ctl.post_traffic_stop(FakeReq()))
        self.assertEqual(status, 200)
        self.assertFalse(self.engine.running)

    def test_engine_offline_returns_503(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        config.ENGINE_BASE = "http://127.0.0.1:%d" % port
        status, body = resp_json(self.ctl.get_traffic_status(FakeReq()))
        self.assertEqual(status, 503)
        self.assertEqual(body["error"], "traffic_engine_unavailable")
        self.assertFalse(body["ok"])


if __name__ == "__main__":
    unittest.main()
