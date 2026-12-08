#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Flask 侧 /api/topology/apply* 的转发与 spec 落盘测试。

用假 agent HTTP 服务，不接触 Ryu / Mininet。
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config  # noqa: E402
from backend import topology_service as ts  # noqa: E402

BASE_SPEC = {
    "version": 1,
    "name": "base",
    "switches": [{"name": "s1", "dpid": 1, "x": 0, "y": 0}],
    "hosts": [{"name": "h1", "ip": "10.0.0.1/24",
               "mac": "00:00:00:00:00:01", "x": 10, "y": 10}],
    "links": [{"a": "s1", "b": "h1", "port_a": 1, "port_b": 1,
               "bw": 100.0, "delay_ms": 2.0, "loss": 0.0}],
}

NEW_SPEC = {
    "version": 1,
    "name": "next",
    "switches": [{"name": "s5", "dpid": 5, "x": 0, "y": 0}],
    "hosts": [{"name": "h9", "ip": "10.0.0.9/24",
               "mac": "00:00:00:00:00:09", "x": 10, "y": 10}],
    "links": [{"a": "s5", "b": "h9", "port_a": 1, "port_b": 1,
               "bw": 10.0, "delay_ms": 1.0, "loss": 0.0}],
}


class FakeAgentHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/topology/apply":
            self.server.seen.append(body)
            self._send(202, {"ok": True, "job_id": "job1",
                             "status": "running", "stage": "queued"})
        elif self.path == "/topology/reset":
            self._send(202, {"ok": True, "job_id": "job2",
                             "status": "running", "stage": "queued"})
        else:
            self._send(404, {"error": "not found"})

    def do_GET(self):
        if self.path.startswith("/topology/apply/"):
            job_id = self.path.rsplit("/", 1)[-1]
            self._send(200, {
                "ok": True, "job_id": job_id,
                "status": getattr(self.server, "next_status", "done"),
                "stage": "done", "logs": ["done"], "elapsed_ms": 12,
                "spec": getattr(self.server, "next_spec", NEW_SPEC),
            })
        else:
            self._send(404, {"error": "not found"})


class ApplyProxyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeAgentHandler)
        cls.server.daemon_threads = True
        cls.server.seen = []
        cls.thread = threading.Thread(target=cls.server.serve_forever,
                                      daemon=True)
        cls.thread.start()
        cls.agent_base = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.spec_path = os.path.join(self.tmp.name, "current.json")
        with open(self.spec_path, "w", encoding="utf-8") as handle:
            json.dump(BASE_SPEC, handle)
        with open(self.spec_path, "rb") as handle:
            self.original_bytes = handle.read()
        self.service = ts.TopologyService(
            spec_path=self.spec_path,
            spec_dir=self.tmp.name,
            baseline_path=self.spec_path,
        )
        self.patches = [
            mock.patch.object(config, "AGENT_BASE", self.agent_base),
            mock.patch.object(ts, "_service", self.service),
        ]
        for patch in self.patches:
            patch.start()
        import app as flask_app
        flask_app._reset_apply_registry()
        self.server.next_status = "done"
        self.server.next_spec = NEW_SPEC
        # 关掉后台观察线程：它会在 tearDown 删掉临时目录后继续写盘，
        # 造成 flaky（Directory not empty / 全局 job 集合被旧线程污染）。
        # 结算逻辑由 GET 状态的同步路径覆盖。
        self.watch_patch = mock.patch.object(
            flask_app, "_start_job", lambda data: None
        )
        self.watch_patch.start()
        self.client = flask_app.app.test_client()

    def tearDown(self):
        self.watch_patch.stop()
        for patch in reversed(self.patches):
            patch.stop()
        self.tmp.cleanup()

    def _custom_files(self):
        return sorted(name for name in os.listdir(self.tmp.name)
                      if name.startswith("custom_") and name.endswith(".json"))

    def test_invalid_spec_is_422_without_calling_agent(self):
        before = len(self.server.seen)
        resp = self.client.post("/api/topology/apply",
                                json={"spec": {"switches": [], "hosts": [],
                                               "links": []}})
        self.assertEqual(resp.status_code, 422)
        self.assertEqual(len(self.server.seen), before)

    def test_apply_forwards_normalized_spec(self):
        before = len(self.server.seen)
        resp = self.client.post("/api/topology/apply", json={"spec": NEW_SPEC})
        self.assertEqual(resp.status_code, 202)
        data = resp.get_json()
        self.assertEqual(data["job_id"], "job1")
        self.assertEqual(len(self.server.seen), before + 1)
        forwarded = self.server.seen[-1]["spec"]
        self.assertEqual(forwarded["name"], "next")
        self.assertEqual(forwarded["switches"][0]["dpid"], 5)

    def test_done_saves_new_file_and_keeps_source(self):
        resp = self.client.get("/api/topology/apply/job1")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "done")
        self.assertTrue(data["spec_saved"])
        self.assertTrue(data["active_switched"])
        self.assertEqual(len(self._custom_files()), 1)
        self.assertEqual(data["saved_file"], self._custom_files()[0])
        self.assertEqual(data["active_spec"]["file"], data["saved_file"])
        with open(self.spec_path, "rb") as handle:
            self.assertEqual(handle.read(), self.original_bytes)
        self.assertEqual(self.service.get_spec()["name"], "next")

    def test_same_source_reuses_without_writing(self):
        self.server.next_spec = BASE_SPEC
        resp = self.client.post("/api/topology/apply",
                                json={"spec": BASE_SPEC,
                                      "source_file": "current.json"})
        self.assertEqual(resp.status_code, 202)
        data = self.client.get("/api/topology/apply/job1").get_json()
        self.assertTrue(data["active_switched"])
        self.assertFalse(data["spec_saved"])
        self.assertIsNone(data["saved_to"])
        self.assertEqual(self._custom_files(), [])
        self.assertEqual(data["active_spec"]["file"], "current.json")
        with open(self.spec_path, "rb") as handle:
            self.assertEqual(handle.read(), self.original_bytes)

    def test_changed_source_saves_copy_and_keeps_original(self):
        resp = self.client.post("/api/topology/apply",
                                json={"spec": NEW_SPEC,
                                      "source_file": "current.json"})
        self.assertEqual(resp.status_code, 202)
        data = self.client.get("/api/topology/apply/job1").get_json()
        self.assertTrue(data["spec_saved"])
        self.assertEqual(len(self._custom_files()), 1)
        self.assertNotEqual(data["saved_file"], "current.json")
        with open(self.spec_path, "rb") as handle:
            self.assertEqual(handle.read(), self.original_bytes)

    def test_apply_with_only_source_file(self):
        resp = self.client.post("/api/topology/apply",
                                json={"source_file": "current.json"})
        self.assertEqual(resp.status_code, 202)
        forwarded = self.server.seen[-1]["spec"]
        self.assertEqual(forwarded["name"], "base")
        self.server.next_spec = BASE_SPEC
        data = self.client.get("/api/topology/apply/job1").get_json()
        self.assertEqual(data["active_spec"]["file"], "current.json")
        self.assertEqual(self._custom_files(), [])

    def test_failed_job_keeps_active(self):
        self.server.next_status = "failed"
        resp = self.client.post("/api/topology/apply", json={"spec": NEW_SPEC})
        self.assertEqual(resp.status_code, 202)
        data = self.client.get("/api/topology/apply/job1").get_json()
        self.assertFalse(data["active_switched"])
        self.assertEqual(self._custom_files(), [])
        self.assertEqual(self.service.active_path,
                         os.path.realpath(self.spec_path))

    def test_reset_done_activates_baseline_without_writing(self):
        self.server.next_spec = BASE_SPEC
        resp = self.client.post("/api/topology/reset", json={})
        self.assertEqual(resp.status_code, 202)
        data = self.client.get("/api/topology/apply/job2").get_json()
        self.assertTrue(data["active_switched"])
        self.assertFalse(data["spec_saved"])
        self.assertEqual(data["active_spec"]["file"], "current.json")
        self.assertEqual(self._custom_files(), [])

    def test_missing_spec_is_400(self):
        resp = self.client.post("/api/topology/apply", json={})
        self.assertEqual(resp.status_code, 400)

    def test_missing_source_file_is_404(self):
        resp = self.client.post("/api/topology/apply",
                                json={"source_file": "ghost.json"})
        self.assertEqual(resp.status_code, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
