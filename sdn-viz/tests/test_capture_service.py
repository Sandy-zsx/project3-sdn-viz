#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T34：压测采集服务（不依赖真实 P3/Mininet）。"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend.capture_service import (CaptureError, CaptureService,
                                     _summary)  # noqa: E402
from topology_spec import normalize_spec, topology_signature  # noqa: E402


def grid_spec():
    with open(os.path.join(ROOT, "topology_specs", "p3_grid4x4.json"),
              encoding="utf-8") as fh:
        return normalize_spec(json.load(fh))


def fake_topology(spec):
    return {
        "links": [{
            "src": link["a"], "dst": link["b"],
            "utilization": 45.0, "capacity_mbps": link["bw"],
            "tx_bps": 3600000, "rx_bps": 1200000, "status": "up",
        } for link in spec["links"]],
        "hosts": [], "nodes": [], "mst_edges": [],
    }


class SignatureTest(unittest.TestCase):
    def test_matches_bundled_manifest(self):
        spec = grid_spec()
        with open(os.path.join(ROOT, "static", "data", "p3_showcase",
                               "index.json"), encoding="utf-8") as fh:
            index = json.load(fh)
        expected = [t for t in index["topologies"]
                    if t["id"] == "p3_grid4x4"][0]["signature"]
        self.assertEqual(topology_signature(spec), expected)


class CaptureServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.spec = grid_spec()
        self._running = True
        self.service = CaptureService(
            directory=self.tmp.name,
            sample_interval=0.03,
            spec_getter=lambda: self.spec,
            topology_getter=lambda: fake_topology(self.spec),
            metrics_getter=lambda: {
                "ok": True, "max_util": 50.0, "avg_util": 10.0,
                "active_flows": 2, "ts": time.time(),
            },
            status_getter=lambda: {
                "running": self._running,
                "active_flows": 2 if self._running else 0,
                "flows": ([
                    {"flow_id": "f1", "src": "h1", "dst": "h4",
                     "switch_path": ["s1", "s5", "s16"],
                     "hops": 2},
                    {"flow_id": "f2", "src": "h2", "dst": "h4",
                     "switch_path": ["s4", "s8", "s12", "s16"],
                     "hops": 3},
                ] if self._running else []),
            },
            algo_getter=lambda: {"strategy": "spf"},
        )

    def tearDown(self):
        try:
            self.service.stop("test_cleanup")
        except Exception:
            pass
        self.tmp.cleanup()

    def test_capture_finalize_and_apis(self):
        meta = self.service.start(
            "heavy", "unit test",
            params={"rate_mbps": 5, "flow_count": 4},
            trace={"flows": [{"src": "h1", "dst": "h4",
                              "rate_mbps": 5, "duration_s": 60}]})
        self.assertTrue(meta["id"].startswith("cap_"))
        self.assertEqual(meta["label"], "heavy")
        time.sleep(0.12)
        status = self.service.status()
        self.assertIsNotNone(status["active"])
        self.assertGreater(status["active"]["samples"], 0)
        last = self.service.stop("traffic_stop")
        self.assertIsNotNone(last)
        self.assertTrue(last["summary"]["samples"] >= 1)
        self.assertIsNotNone(last["summary"]["peak_max_util"])
        self.assertTrue(last["summary"]["valid"])
        self.assertEqual(last["summary"]["mean_hops"], 2.5)
        self.assertEqual(last["summary"]["mean_switch_hops"], 3.5)
        self.assertEqual(last["summary"]["hops_source"], "live_route")
        self.assertEqual(last["summary"]["flows_seen"], 2)
        self.assertEqual(last["summary"]["mean_link_peak_util"], 45.0)
        self.assertEqual(last["summary"]["mean_active_link_peak_util"], 45.0)
        self.assertEqual(last["summary"]["active_links"], 28)
        files = [p for p in Path(self.tmp.name).glob("cap_*.json")]
        self.assertEqual(len(files), 1)
        detail = self.service.get_capture(last["id"])
        self.assertEqual(detail["source"], "local")
        self.assertGreater(len(detail["samples"]), 0)
        self.assertEqual(detail["topology_signature"],
                         topology_signature(self.spec))
        listed = self.service.list_captures()
        self.assertEqual(listed[0]["id"], last["id"])
        datasets = self.service.datasets(signature=detail["topology_signature"])
        self.assertEqual(datasets[0]["id"], last["id"])
        self.assertEqual(self.service.topologies()["topologies"][0]["captures"], 1)
        # 文件写完后 active 清空
        self.assertIsNone(self.service.status()["active"])

    def test_capture_without_flows_is_invalid(self):
        service = CaptureService(
            directory=self.tmp.name, sample_interval=0.03,
            spec_getter=lambda: self.spec,
            topology_getter=lambda: fake_topology(self.spec),
            metrics_getter=lambda: {
                "max_util": 0.005, "avg_util": 0.002,
                "active_flows": 0, "ts": time.time()},
            status_getter=lambda: {"running": True, "active_flows": 0},
            algo_getter=lambda: {"strategy": "custom"},
        )
        service.start("heavy", "no flows")
        time.sleep(0.08)
        last = service.stop("traffic_stop")
        self.assertFalse(last["summary"]["valid"])

    def test_engine_stop_finalizes(self):
        self.service.start("light", "", params={"rate_mbps": 1})
        time.sleep(0.05)
        self._running = False
        deadline = time.time() + 2.0
        while time.time() < deadline:
            if self.service.status()["active"] is None:
                break
            time.sleep(0.05)
        self.assertIsNone(self.service.status()["active"])
        self.assertEqual(self.service.status()["last"]["reason"],
                         "engine_stopped")

    def test_invalid_id_and_bad_files(self):
        with self.assertRaises(CaptureError):
            self.service.get_capture("../etc/passwd")
        bad = Path(self.tmp.name) / "cap_bad.json"
        bad.write_text("not json", encoding="utf-8")
        self.assertEqual(self.service.list_captures(), [])


class CaptureSummaryMetricsTest(unittest.TestCase):
    def test_mean_link_peak_is_mean_of_per_link_peaks(self):
        samples = [
            {"max_util": 30.0, "avg_util": 20.0, "active_flows": 1,
             "links": {"a|b": {"utilization": 10.0},
                       "b|c": {"utilization": 30.0},
                       "c|d": {"utilization": 0.0}}},
            {"max_util": 25.0, "avg_util": 15.0, "active_flows": 1,
             "links": {"a|b": {"utilization": 20.0},
                       "b|c": {"utilization": 5.0},
                       "c|d": {"utilization": 0.0}}},
        ]
        summary = _summary(samples, 10.0)
        # a|b peak 20, b|c peak 30 -> (20 + 30) / 2
        self.assertAlmostEqual(summary["mean_link_peak_util"], 16.667, places=3)
        # 活跃链路只算 a|b / b|c，c|d 峰值 0 不计入分母
        self.assertEqual(summary["mean_active_link_peak_util"], 25.0)
        self.assertEqual(summary["active_links"], 2)
        self.assertNotEqual(summary["mean_avg_util"],
                            summary["mean_active_link_peak_util"])


class CaptureRoutesTest(unittest.TestCase):
    def test_read_only_routes(self):
        import app as webapp
        from unittest import mock
        tmp = tempfile.TemporaryDirectory()
        spec = grid_spec()
        service = CaptureService(
            directory=tmp.name, sample_interval=0.03,
            spec_getter=lambda: spec,
            topology_getter=lambda: fake_topology(spec),
            metrics_getter=lambda: {
                "max_util": 12.5, "avg_util": 3.0,
                "active_flows": 2, "ts": time.time()},
            status_getter=lambda: {"running": True, "active_flows": 2},
            algo_getter=lambda: {"strategy": "custom"},
        )
        try:
            service.start("heavy", "route test")
            time.sleep(0.08)
            last = service.stop("done")
            with mock.patch.object(webapp, "get_capture_service",
                                   return_value=service):
                client = webapp.app.test_client()
                status = client.get("/api/captures/status")
                self.assertEqual(status.status_code, 200)
                self.assertIsNone(status.get_json()["active"])
                listing = client.get("/api/captures")
                self.assertEqual(listing.status_code, 200)
                self.assertGreaterEqual(len(listing.get_json()["captures"]), 1)
                one = client.get("/api/captures/" + last["id"])
                self.assertEqual(one.status_code, 200)
                self.assertEqual(one.get_json()["id"], last["id"])
                ds = client.get("/api/showcase/datasets?signature=" +
                                topology_signature(spec))
                self.assertEqual(ds.status_code, 200)
                self.assertEqual(len(ds.get_json()["datasets"]), 1)
                tops = client.get("/api/showcase/topologies")
                self.assertEqual(tops.status_code, 200)
                self.assertEqual(
                    tops.get_json()["topologies"][0]["signature"],
                    topology_signature(spec))
                bad = client.get("/api/captures/not-an-id")
                self.assertEqual(bad.status_code, 400)
        finally:
            try:
                service.stop("cleanup")
            except Exception:
                pass
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
