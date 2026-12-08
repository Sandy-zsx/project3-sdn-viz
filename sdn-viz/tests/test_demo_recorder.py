#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T35：funnel 一键录制（使用假 P3/agent，不重建真实网络）。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import agent_client, demo_recorder, p3_client  # noqa: E402


class DemoRecorderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.limit_dir = base / "limitation"
        self.index_path = base / "index.json"
        index = json.loads(
            (Path(ROOT) / "static/data/p3_showcase/index.json").read_text(
                encoding="utf-8"))
        self.index_path.write_text(json.dumps(index), encoding="utf-8")
        self.trace = base / "trace.json"
        self.trace.write_text(json.dumps({"flows": [
            {"id": "snk1", "t": 0, "src": src, "dst": "h4",
             "rate_mbps": 6, "duration_s": 45}
            for src in ("h1", "h2", "h3")
        ]}), encoding="utf-8")
        self.recorder = demo_recorder.DemoRecorder(
            base_url="http://127.0.0.1:1",
            trace_path=str(self.trace),
            limitation_dir=self.limit_dir,
            index_path=self.index_path)
        self.state = {"active": 0, "running": False}

    def tearDown(self):
        self.tmp.cleanup()

    def _traffic_start(self, body):
        self.state["active"] = 3
        self.state["running"] = True
        return {"ok": True, "started": True}

    def _traffic_stop(self):
        self.state["active"] = 0
        self.state["running"] = False
        return {"ok": True, "stopped_flows": 3}

    def _traffic_status(self):
        flows = ([{"flow_id": "fnl%d" % i, "src": src, "dst": "h4"}
                  for i, src in enumerate(("h1", "h2", "h3"))]
                 if self.state["active"] else [])
        return {"ok": True, "running": self.state["running"],
                "active_flows": self.state["active"], "flows": flows,
                "errors": [], "totals": {"started": 3}}

    def _topology(self):
        spec = json.loads(
            (Path(ROOT) / "topology_specs/p3_funnel_single_sink.json").read_text(
                encoding="utf-8"))
        return {"links": [{"src": l["a"], "dst": l["b"],
                           "utilization": 88.0,
                           "capacity_mbps": l["bw"]}
                          for l in spec["links"]]}

    def test_full_recording_writes_offline_capture(self):
        def fake_http(method, path, body=None, timeout=10):
            if path == "/api/topology/apply":
                return {"job_id": "job1"}
            if path.startswith("/api/topology/apply/"):
                return {"status": "done"}
            raise AssertionError(path)

        with mock.patch.object(agent_client, "get_health",
                               return_value={"rebuilding": False}), \
             mock.patch.object(agent_client, "validate_p3",
                               return_value={"p3_ready": True,
                                             "reason": "ok"}), \
             mock.patch.object(p3_client, "traffic_start",
                               side_effect=self._traffic_start), \
             mock.patch.object(p3_client, "traffic_stop",
                               side_effect=self._traffic_stop), \
             mock.patch.object(p3_client, "traffic_status",
                               side_effect=self._traffic_status), \
             mock.patch.object(p3_client, "metrics_current",
                               return_value={"max_util": 90.0,
                                             "avg_util": 20.0,
                                             "active_flows": 2,
                                             "ts": 1.0}), \
             mock.patch.object(p3_client, "topology",
                               side_effect=self._topology), \
             mock.patch.object(p3_client, "algo_status",
                               return_value={"strategy": "custom"}), \
             mock.patch.object(self.recorder, "_http_json",
                               side_effect=fake_http), \
             mock.patch.object(demo_recorder, "RECORD_SECONDS", 0.08), \
             mock.patch.object(demo_recorder, "TAIL_SECONDS", 0.06), \
             mock.patch.object(demo_recorder, "SAMPLE_INTERVAL", 0.02):
            self.recorder.start()
            result = self.recorder.wait(5.0)
        self.assertFalse(result["active"])
        self.assertEqual(result["stage"], "done", result)
        payload = result["result"]
        self.assertTrue(payload["url"].startswith(
            "/static/data/p3_showcase/limitation/funnel_capture_"))
        path = self.limit_dir / payload["file"]
        self.assertTrue(path.exists())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["topology_id"], "p3_funnel_single_sink")
        self.assertGreater(len(data["samples"]), 0)
        self.assertEqual(data["min_cut_link"]["a"], "h4")
        self.assertEqual(data["min_cut_link"]["capacity_mbps"], 10.0)
        index = json.loads(self.index_path.read_text(encoding="utf-8"))
        funnel = [t for t in index["topologies"]
                  if t["id"] == "p3_funnel_single_sink"][0]
        self.assertTrue(funnel["capabilities"]["limitation"])
        self.assertEqual(funnel["limitation"]["file"],
                         "limitation/" + payload["file"])

    def test_default_trace_starts_all_sources_and_congests_h4(self):
        path = Path(demo_recorder.TRACE_PATH)
        self.assertTrue(path.exists(), path)
        data = json.loads(path.read_text(encoding="utf-8"))
        flows = data["flows"]
        self.assertEqual({f["src"] for f in flows}, {"h1", "h2", "h3"})
        self.assertTrue(all(f["dst"] == "h4" for f in flows))
        early = [f for f in flows if f["t"] <= demo_recorder.TRACE_START_WINDOW]
        self.assertGreaterEqual(
            sum(f["rate_mbps"] for f in early),
            demo_recorder.MIN_OFFERED_MBPS)
        for src in ("h1", "h2", "h3"):
            cover = max(f["t"] + f["duration_s"] for f in flows
                        if f["src"] == src)
            self.assertGreaterEqual(
                cover,
                demo_recorder.RECORD_SECONDS + demo_recorder.WARMUP_SECONDS)

    def test_waits_for_congestion_before_recording(self):
        with mock.patch.object(p3_client, "metrics_current",
                               return_value={"max_util": 20.0,
                                             "active_flows": 3}), \
             mock.patch.object(demo_recorder, "WARMUP_INTERVAL", 0.01):
            with self.assertRaises(demo_recorder.RecorderError) as ctx:
                self.recorder._wait_congestion(0.03)
        self.assertEqual(ctx.exception.code, "congestion_not_reached")

    def test_rejects_trace_that_cannot_congest_h4(self):
        bad = Path(self.tmp.name) / "bad.json"
        bad.write_text(json.dumps({"flows": [
            {"id": "x1", "t": 0, "src": "h2", "dst": "h4",
             "rate_mbps": 2, "duration_s": 30},
            {"id": "x2", "t": 0, "src": "h3", "dst": "h4",
             "rate_mbps": 2, "duration_s": 30},
        ]}), encoding="utf-8")
        recorder = demo_recorder.DemoRecorder(
            base_url="http://127.0.0.1:1", trace_path=str(bad),
            limitation_dir=self.limit_dir, index_path=self.index_path)
        with self.assertRaises(demo_recorder.RecorderError) as ctx:
            recorder.start()
        self.assertEqual(ctx.exception.code, "trace_not_congesting")
        self.assertFalse(recorder.status()["active"])

    def test_busy_and_missing_trace(self):
        self.recorder._state["active"] = True
        with self.assertRaises(demo_recorder.RecorderError) as ctx:
            self.recorder.start()
        self.assertEqual(ctx.exception.status, 409)
        self.recorder._state["active"] = False
        os.unlink(self.trace)
        with self.assertRaises(demo_recorder.RecorderError) as ctx:
            self.recorder.start()
        self.assertEqual(ctx.exception.code, "trace_not_found")


class DemoRecorderRoutesTest(unittest.TestCase):
    def test_status_and_busy_contract(self):
        import app as webapp
        fake = mock.Mock()
        fake.start.side_effect = demo_recorder.RecorderError(
            "busy", 409, "recorder_busy")
        fake.status.return_value = {"ok": True, "active": False,
                                    "stage": "idle"}
        with mock.patch.object(webapp, "get_recorder", return_value=fake):
            client = webapp.app.test_client()
            resp = client.post("/api/demo/record_funnel", json={})
            self.assertEqual(resp.status_code, 409)
            self.assertEqual(resp.get_json()["error"], "recorder_busy")
            status = client.get("/api/demo/record_funnel/status")
            self.assertEqual(status.status_code, 200)
            self.assertFalse(status.get_json()["active"])


if __name__ == "__main__":
    unittest.main()
