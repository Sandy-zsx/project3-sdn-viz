#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Flask API 冒烟测试：假 Ryu / 假 agent，不接触真实网络。"""
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config  # noqa: E402
from backend import ai_service  # noqa: E402
from backend import topology_service as ts  # noqa: E402

SPEC = {
    "version": 1,
    "name": "line2",
    "switches": [
        {"name": "s1", "dpid": 1, "x": 100, "y": 100},
        {"name": "s2", "dpid": 2, "x": 300, "y": 100},
    ],
    "hosts": [
        {"name": "h1", "ip": "10.0.0.1/24", "mac": "00:00:00:00:00:01",
         "x": 40, "y": 40},
        {"name": "h2", "ip": "10.0.0.2/24", "mac": "00:00:00:00:00:02",
         "x": 360, "y": 40},
    ],
    "links": [
        {"a": "s1", "b": "s2", "port_a": 1, "port_b": 1,
         "bw": 100, "delay_ms": 2, "loss": 0},
        {"a": "s1", "b": "h1", "port_a": 2, "port_b": 1,
         "bw": 100, "delay_ms": 2, "loss": 0},
        {"a": "s2", "b": "h2", "port_a": 2, "port_b": 1,
         "bw": 100, "delay_ms": 2, "loss": 0},
    ],
}

TOPO = {
    "switches": [{"dpid": "1"}, {"dpid": "2"}],
    "links": [{"src_dpid": 1, "src_port": 1, "dst_dpid": 2, "dst_port": 1}],
    "hosts": [
        {"mac": "00:00:00:00:00:01", "dpid": 1, "port": 2},
        {"mac": "00:00:00:00:00:02", "dpid": 2, "port": 2},
    ],
    "topo_settled": True,
    "half_links": [],
}

AGENT_HOSTS = [
    {"name": "h1", "ip": "10.0.0.1", "mac": "00:00:00:00:00:01"},
    {"name": "h2", "ip": "10.0.0.2", "mac": "00:00:00:00:00:02"},
]


class FakeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    kind = "ryu"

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
        if self.kind == "ryu":
            if self.path == "/stats/switches":
                self._send(200, [1, 2])
            elif self.path == "/topology":
                self._send(200, TOPO)
            elif self.path.startswith("/stats/flow/"):
                self._send(200, {self.path.rsplit("/", 1)[-1]: []})
            else:
                self._send(404, {"error": "not found"})
            return
        if self.path == "/health":
            self._send(200, {"version": "1.6", "status": 200})
        elif self.path == "/hosts":
            self._send(200, AGENT_HOSTS)
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.kind == "ryu" and self.path == "/stats/flowentry/delete":
            self.server.seen.append(body)
            self.server.flow_seen.append(("delete", body))
            self._send(200, {"result": "ok"})
            return
        if self.kind == "ryu" and self.path == "/stats/flowentry/add":
            self.server.seen.append(body)
            self.server.flow_seen.append(("add", body))
            # ofctl_rest 真实行为：200 + 空 body
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.kind == "agent" and self.path == "/ping":
            self.server.seen.append(body)
            self._send(200, {"ok": True, "echo": body})
            return
        self._send(404, {"error": "not found"})


def start_fake(kind):
    handler = type("Handler", (FakeHandler,), {"kind": kind})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    server.seen = []
    server.flow_seen = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, "http://127.0.0.1:%d" % server.server_address[1]


def closed_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ryu_server, cls.ryu_base = start_fake("ryu")
        cls.agent_server, cls.agent_base = start_fake("agent")

    @classmethod
    def tearDownClass(cls):
        for server in (cls.ryu_server, cls.agent_server):
            server.shutdown()
            server.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.spec_path = os.path.join(self.tmp.name, "current.json")
        with open(self.spec_path, "w", encoding="utf-8") as handle:
            json.dump(SPEC, handle)
        self.service = ts.TopologyService(
            spec_path=self.spec_path, spec_dir=self.tmp.name)
        self.patches = [
            mock.patch.object(config, "RYU_BASE", self.ryu_base),
            mock.patch.object(config, "AGENT_BASE", self.agent_base),
            mock.patch.object(config, "P3_REST",
                              "http://127.0.0.1:%d" % closed_port()),
            mock.patch.object(config, "P3_ENGINE",
                              "http://127.0.0.1:%d" % closed_port()),
            mock.patch.object(ts, "_service", self.service),
        ]
        for patch in self.patches:
            patch.start()
        import app as flask_app
        flask_app._reset_apply_registry()
        self.client = flask_app.app.test_client()
        self.ryu_server.flow_seen.clear()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        self.tmp.cleanup()

    # ------------------------------------------------------------ health
    def test_health_online(self):
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["ryu"]["online"])
        self.assertTrue(data["agent"]["online"])
        self.assertEqual(data["agent"]["version"], "1.6")
        self.assertTrue(data["topology_ready"])

    def test_health_agent_offline(self):
        with mock.patch.object(config, "AGENT_BASE",
                               "http://127.0.0.1:%d" % closed_port()):
            resp = self.client.get("/api/health")
        data = resp.get_json()
        self.assertFalse(data["ok"])
        self.assertFalse(data["agent"]["online"])

    # ------------------------------------------------------------ AI
    def test_ai_status_configured_no_key_leak(self):
        with mock.patch.object(config, "DEEPSEEK_API_KEY", "sk-test-secret"):
            resp = self.client.get("/api/ai/status")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["configured"])
        self.assertEqual(data["model"], "deepseek-chat")
        body = resp.get_data(as_text=True)
        self.assertNotIn("sk-test-secret", body)
        self.assertNotIn("api_key", body.lower())

    def test_ai_topology_invalid_twice_returns_422(self):
        bad = ('{"version":1,"name":"bad","switches":[],'
               '"hosts":[],"links":[]}')
        payload = {"choices": [{"message": {"content": bad}}]}
        fake = mock.Mock(status_code=200)
        fake.json.return_value = payload
        with mock.patch.object(config, "DEEPSEEK_API_KEY", "sk-test-secret"), \
                mock.patch.object(ai_service.requests, "post",
                                  return_value=fake) as post:
            resp = self.client.post("/api/ai/topology",
                                    json={"prompt": "生成一个坏拓扑"})
        self.assertEqual(post.call_count, 2)
        self.assertEqual(resp.status_code, 422)
        data = resp.get_json()
        self.assertFalse(data["ok"])
        self.assertEqual(data["error"], "ai_invalid_topology")
        self.assertIn("不合法", data["message"])
        self.assertNotIn("sk-test-secret", resp.get_data(as_text=True))

    # ------------------------------------------------------------ topology
    def test_topology_snapshot(self):
        resp = self.client.get("/api/topology")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["ready"])
        self.assertEqual(data["source"], "live")
        self.assertEqual(data["summary"], {
            "n_switches": 2,
            "n_hosts": 2,
            "n_links": 3,
            "n_discovered_switches": 2,
            "n_discovered_hosts": 2,
            "n_discovered_links": 3,
        })
        self.assertEqual(data["warnings"], [])
        link = [l for l in data["links"] if l["a"] == "s1" and l["b"] == "s2"][0]
        self.assertTrue(link["discovered"])
        self.assertIsNone(link["weight"])
        self.assertFalse(link["failed"])

    def test_topology_ryu_offline(self):
        with mock.patch.object(config, "RYU_BASE",
                               "http://127.0.0.1:%d" % closed_port()):
            resp = self.client.get("/api/topology")
        self.assertEqual(resp.status_code, 502)
        data = resp.get_json()
        self.assertFalse(data["ok"])
        self.assertEqual(data["error"], "ryu_unreachable")

    # ------------------------------------------------------------ spec
    def test_spec_returns_file(self):
        data = self.client.get("/api/spec").get_json()
        self.assertEqual(data["spec"]["name"], "line2")

    def test_spec_validate_ok(self):
        resp = self.client.post("/api/spec/validate", json={"spec": SPEC})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["summary"]["n_links"], 3)

    def test_spec_validate_invalid(self):
        resp = self.client.post("/api/spec/validate",
                                json={"switches": [], "hosts": [],
                                      "links": []})
        self.assertEqual(resp.status_code, 422)
        self.assertEqual(resp.get_json()["error"], "spec_invalid")

    def test_spec_validate_missing_body(self):
        resp = self.client.post("/api/spec/validate", json="not-a-spec")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "missing_spec")

    # ------------------------------------------------------------ path
    def test_path_bfs(self):
        data = self.client.get("/api/path?src=h1&dst=h2").get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["path"], ["h1", "s1", "s2", "h2"])
        self.assertEqual(data["sw_path"], [1, 2])

    def test_path_missing_params(self):
        resp = self.client.get("/api/path")
        self.assertEqual(resp.status_code, 400)

    def test_path_unknown_host(self):
        resp = self.client.get("/api/path?src=ghost&dst=h2")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "unknown_host")

    def test_path_dfs(self):
        data = self.client.get("/api/path?src=h1&dst=h2&mode=dfs").get_json()
        self.assertEqual(data["mode"], "dfs")
        self.assertEqual(data["path"], ["h1", "s1", "s2", "h2"])
        self.assertEqual(data["sw_path"], [1, 2])
        self.assertTrue(data["completed"])

    def test_path_apply_installs_flows(self):
        resp = self.client.post("/api/path/apply", json={
            "src": "h1", "dst": "h2", "mode": "bfs",
            "bidirectional": True,
        })
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["flows_installed"], 4)
        adds = [body for kind, body in self.ryu_server.flow_seen
                if kind == "add"]
        self.assertEqual(len(adds), 4)
        self.assertTrue(all(body["dpid"] for body in adds))
        self.assertEqual(adds[0]["match"],
                         {"eth_dst": "00:00:00:00:00:02"})
        self.assertEqual(adds[0]["actions"],
                         [{"type": "OUTPUT", "port": 1}])
        self.assertEqual(adds[0]["cookie"], 0xD20D)
        self.assertEqual(adds[0]["priority"], 150)
        self.assertEqual(adds[0]["idle_timeout"], 30)

    def test_path_clear_pair(self):
        resp = self.client.post("/api/path/clear", json={
            "src": "h1", "dst": "h2", "bidirectional": True,
        })
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["delete_requests"], 4)
        deletes = [body for kind, body in self.ryu_server.flow_seen
                   if kind == "delete"]
        self.assertEqual(len(deletes), 4)
        self.assertTrue(all(body["dpid"] for body in deletes))
        self.assertTrue(all(body["match"].get("eth_dst") for body in deletes))

    def test_path_apply_rich_error(self):
        resp = self.client.post("/api/path/apply", json={
            "src": "h1", "dst": "ghost",
        })
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "unknown_host")

    # ------------------------------------------------------------ 代理
    def test_ryu_proxy_and_no_store(self):
        resp = self.client.get("/stats/switches")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json(), [1, 2])
        self.assertEqual(resp.headers.get("Cache-Control"), "no-store")

    def test_agent_fallback_proxy(self):
        before = len(self.agent_server.seen)
        resp = self.client.post("/api/ping", json={"src": "h1", "dst": "h2"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(self.agent_server.seen), before + 1)
        self.assertEqual(self.agent_server.seen[-1]["src"], "h1")
        self.assertTrue(resp.get_json()["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
