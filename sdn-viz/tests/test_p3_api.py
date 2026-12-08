#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T24：P3 REST 适配、Flask 显式路由、health 聚合与拓扑字段合并。"""
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import app as webapp  # noqa: E402
import config  # noqa: E402
from backend import p3_client  # noqa: E402
from backend.topology_service import TopologyService  # noqa: E402
from topology_spec import normalize_spec  # noqa: E402
import start_all  # noqa: E402

P3_TOPO = {
    "ok": True,
    "nodes": [],
    "links": [
        {"id": "s1-s2", "type": "switch", "src": "s1", "dst": "s2",
         "weight": 1.0, "status": "up", "capacity_mbps": 10.0,
         "utilization": 87.5, "tx_bps": 8.75e6, "rx_bps": 1.2e6},
        {"id": "h1-s1", "type": "host", "src": "h1", "dst": "s1",
         "host": "h1", "weight": 1.0, "status": "up",
         "capacity_mbps": 10.0, "utilization": 12.0,
         "tx_bps": 1.2e6, "rx_bps": 0.0},
    ],
    "hosts": [], "mst_edges": [],
    "meta": {"strategy": "custom", "max_utilization": 87.5,
             "avg_utilization": 49.75, "mst_ready": False},
}


class FakeP3Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "FakeP3/1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/health":
            self._send(200, {
                "ok": True, "controller": "project3", "strategy": "spf",
                "topology": {"ready": True, "switches": 2, "hosts": 4}})
        elif path == "/api/algo/status":
            self._send(200, {"ok": True, "strategy": "spf",
                             "default_flows_installed": 8,
                             "active_flows": 0})
        elif path == "/api/topology":
            self._send(200, P3_TOPO)
        elif path == "/api/traffic/status":
            self._send(200, {"ok": True, "running": False, "active_flows": 0})
        elif path == "/api/metrics/history":
            self.server.seen.append(("history", self.path))
            self._send(200, {"ok": True, "samples": []})
        elif path == "/api/metrics/current":
            self._send(200, {"ok": True, "max_util": 87.5, "avg_util": 49.75})
        elif path == "/api/experiments/scenarios":
            self._send(200, {"ok": True, "scenarios": [{"id": "dumbbell"}]})
        elif path.startswith("/api/experiments/scenarios/"):
            self._send(200, {"ok": True, "id": path.rsplit("/", 1)[-1]})
        elif path == "/api/traffic/start":
            self._send(405, {"ok": False, "error": "wrong_method",
                             "message": "POST required"})
        else:
            self._send(404, {"ok": False, "error": "not_found",
                             "message": "unknown %s" % path})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/api/traffic/start":
            self.server.seen.append(("traffic_start", body))
            self._send(200, {"ok": True, "started": True})
        elif self.path == "/api/traffic/stop":
            self._send(200, {"ok": True, "stopped_flows": 0})
        elif self.path == "/api/algo/switch":
            self.server.seen.append(("algo_switch", body))
            self._send(200, {"ok": True, "strategy": body.get("strategy"),
                             "previous": "spf"})
        else:
            self._send(404, {"ok": False, "error": "not_found",
                             "message": "unknown"})

class FakeEngineHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        body = json.dumps({"ok": True, "running": False,
                           "active_flows": 0}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class FakeRyuHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        body = json.dumps([1, 2]).encode("utf-8") if self.path == "/stats/switches" else b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class FakeAgentHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        if self.path == "/p3/validate":
            payload = {"ok": True, "p3_ready": True, "reason": "ok",
                       "checks": {"hosts": {"ok": True}},
                       "expected_default_flows": 8,
                       "installed_default_flows": 8}
        else:
            payload = {"ok": True, "version": "1.6", "rebuilding": False,
                       "spec": "p3_grid4x4",
                       "p3_traffic": {"running": False, "active_flows": 0,
                                      "ready": True, "p3_ready": True,
                                      "reason": "ok"}}
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def start_server(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    server.seen = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, "http://127.0.0.1:%d" % server.server_address[1]


class P3ClientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.base = start_server(FakeP3Handler)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.patch = mock.patch.object(config, "P3_REST", self.base)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_methods(self):
        self.assertEqual(p3_client.health()["controller"], "project3")
        self.assertEqual(len(p3_client.topology()["links"]), 2)
        self.assertEqual(p3_client.algo_status()["default_flows_installed"], 8)
        self.assertEqual(p3_client.metrics_history(30)["samples"], [])
        self.assertEqual(p3_client.scenario("dumbbell")["id"], "dumbbell")
        self.assertTrue(p3_client.traffic_start({"profile": "small"})["started"])

    def test_p3_error_contract(self):
        with self.assertRaises(p3_client.P3Error) as ctx:
            p3_client._request("GET", "/no-such")
        self.assertEqual(ctx.exception.status, 404)
        self.assertEqual(ctx.exception.code, "not_found")


class AppP3RoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p3, cls.p3_base = start_server(FakeP3Handler)
        cls.engine, cls.engine_base = start_server(FakeEngineHandler)
        cls.ryu, cls.ryu_base = start_server(FakeRyuHandler)
        cls.agent, cls.agent_base = start_server(FakeAgentHandler)
        cls.client = webapp.app.test_client()

    @classmethod
    def tearDownClass(cls):
        for server in (cls.p3, cls.engine, cls.ryu, cls.agent):
            server.shutdown()
            server.server_close()

    def setUp(self):
        patches = [
            mock.patch.object(config, "P3_REST", self.p3_base),
            mock.patch.object(config, "P3_ENGINE", self.engine_base),
            mock.patch.object(config, "RYU_BASE", self.ryu_base),
            mock.patch.object(config, "AGENT_BASE", self.agent_base),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def test_health_aggregation(self):
        resp = self.client.get("/api/health")
        data = resp.get_json()
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(data["p3"]["online"])
        self.assertTrue(data["p3"]["topology_ready"])
        self.assertEqual(data["p3"]["default_flows_installed"], 8)
        self.assertTrue(data["engine"]["online"])
        self.assertTrue(data["p3_ready"])

    def test_validate_and_start_block(self):
        resp = self.client.get("/api/p3/validate")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["p3_ready"])
        with mock.patch.object(
                webapp.agent_client, "validate_p3",
                return_value={"ok": True, "p3_ready": False,
                              "reason": "存在非 10 Mbps 链路",
                              "checks": {"bw": {"ok": False}}}):
            resp = self.client.post("/api/traffic/start",
                                    json={"profile": "small"})
        self.assertEqual(resp.status_code, 409)
        data = resp.get_json()
        self.assertEqual(data["error"], "p3_topology_unsupported")
        self.assertIn("10 Mbps", data["message"])
        self.assertFalse(data["checks"]["bw"]["ok"])

    def test_explicit_routes(self):
        self.assertEqual(self.client.get("/api/p3/health").status_code, 200)
        self.assertEqual(self.client.get("/api/traffic/status").status_code, 200)
        self.assertEqual(self.client.get("/api/algo/status").status_code, 200)
        resp = self.client.post("/api/algo/switch",
                                json={"strategy": "custom"})
        self.assertEqual(resp.get_json()["strategy"], "custom")
        resp = self.client.post("/api/traffic/start",
                                json={"profile": "small"})
        self.assertTrue(resp.get_json()["started"])
        self.assertEqual(
            self.client.get("/api/metrics/history?limit=30").status_code, 200)
        self.assertEqual(
            self.client.get("/api/experiments/scenarios").status_code, 200)
        self.assertEqual(
            self.client.get("/api/experiments/scenarios/dumbbell").status_code,
            200)

    def test_bad_json_is_400(self):
        resp = self.client.post("/api/algo/switch", data="not-json",
                                content_type="application/json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "invalid_json")

    def test_traffic_start_strips_sdnviz_and_starts_capture(self):
        fake = mock.Mock()
        fake.start.return_value = {"id": "cap_test", "label": "heavy"}
        fake.stop.return_value = {"id": "cap_test", "summary": {"samples": 2}}
        with mock.patch.object(webapp, "get_capture_service",
                               return_value=fake):
            resp = self.client.post("/api/traffic/start", json={
                "profile": "small",
                "max_concurrent_flows": 2,
                "trace": {"flows": [{
                    "src": "h1", "dst": "h4", "rate_mbps": 5,
                    "duration_s": 60}]},
                "sdnviz": {"load_label": "heavy", "note": "unit"},
            })
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertEqual(data["capture"]["id"], "cap_test")
            fake.start.assert_called_once()
            args, kwargs = fake.start.call_args
            self.assertEqual(args, ("heavy", "unit"))
            self.assertEqual(kwargs["params"]["flow_count"], 1)
            self.assertEqual(kwargs["params"]["rate_mbps"], 5)
            sent = [item for item in self.p3.seen
                    if item[0] == "traffic_start"][-1][1]
            self.assertNotIn("sdnviz", sent)
            stop = self.client.post("/api/traffic/stop", json={})
            self.assertEqual(stop.status_code, 200)
            self.assertEqual(stop.get_json()["capture"]["id"], "cap_test")

    def test_trace_duration_guard(self):
        resp = self.client.post("/api/traffic/start", json={
            "profile": "small",
            "trace": {"flows": [{
                "id": "long", "t": 0, "src": "h1", "dst": "h4",
                "rate_mbps": 5, "duration_s": 65531}]}})
        self.assertEqual(resp.status_code, 400)
        data = resp.get_json()
        self.assertEqual(data["error"], "invalid_trace_duration")
        self.assertIn("65530", data["message"])


class TopologyMergeTest(unittest.TestCase):
    def test_p3_fields_merge_by_unordered_pair(self):
        raw = {
            "version": 1, "name": "merge",
            "switches": [{"name": "s1", "dpid": 1}, {"name": "s2", "dpid": 2}],
            "hosts": [
                {"name": "h1", "ip": "10.0.0.1/24",
                 "mac": "00:00:00:00:00:01"},
                {"name": "h2", "ip": "10.0.0.2/24",
                 "mac": "00:00:00:00:00:02"},
            ],
            "links": [
                {"a": "s1", "b": "s2", "port_a": 1, "port_b": 1,
                 "bw": 10, "delay_ms": 2, "loss": 0},
                {"a": "s1", "b": "h1", "port_a": 2, "port_b": 1,
                 "bw": 10, "delay_ms": 2, "loss": 0},
                {"a": "s2", "b": "h2", "port_a": 2, "port_b": 1,
                 "bw": 10, "delay_ms": 2, "loss": 0},
            ],
        }
        spec = normalize_spec(raw)
        topo = {
            "switches": [{"dpid": "1"}, {"dpid": "2"}],
            "links": [{"src_dpid": 1, "src_port": 1,
                       "dst_dpid": 2, "dst_port": 1}],
            "hosts": [
                {"mac": "00:00:00:00:00:01", "dpid": 1, "port": 2},
                {"mac": "00:00:00:00:00:02", "dpid": 2, "port": 2},
            ],
            "topo_settled": True, "half_links": [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "merge.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(spec, fh)
            service = TopologyService(spec_path=path, spec_dir=tmp,
                                      baseline_path=path)
            model = service.build_model(spec, topo, [], None,
                                        P3_TOPO, None)
        links = {tuple(sorted((l["a"], l["b"]))): l for l in model["links"]}
        sw = links[("s1", "s2")]
        self.assertAlmostEqual(sw["utilization"], 87.5)
        self.assertEqual(sw["capacity_mbps"], 10.0)
        self.assertEqual(sw["weight"], 1.0)
        self.assertTrue(sw["p3_discovered"])
        host = links[("h1", "s1")]
        self.assertAlmostEqual(host["utilization"], 12.0)
        self.assertEqual(model["p3"]["strategy"], "custom")
        self.assertEqual(model["p3"]["max_utilization"], 87.5)


class StartAllP3Test(unittest.TestCase):
    def test_default_spec_and_agent_argv(self):
        self.assertTrue(str(start_all.DEFAULT_SPEC).endswith("p3_grid4x4.json"))
        args = SimpleNamespace(spec=str(start_all.DEFAULT_SPEC))
        argv = start_all.build_agent_argv(args)
        text = " ".join(argv)
        self.assertIn("--controller-port 6653", text)
        self.assertIn("--ryu-rest http://127.0.0.1:8080", text)
        self.assertIn("--p3-engine-port 8090", text)
        self.assertIn("--p3-hosts h1,h2,h3,h4", text)
        self.assertNotIn("--custom", text)
        self.assertNotIn("topo_discovery.py", text)
        self.assertTrue(any(a.endswith("p3_grid4x4.json") for a in argv))


if __name__ == "__main__":
    unittest.main()
