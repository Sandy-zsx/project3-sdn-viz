#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T9C 拓扑文件库 API 测试（临时目录，不接触 Ryu / Mininet）。"""
import json
import os
import sys
import tempfile
import unittest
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

OTHER_SPEC = {
    "version": 1,
    "name": "other",
    "switches": [{"name": "s9", "dpid": 9, "x": 0, "y": 0}],
    "hosts": [{"name": "h9", "ip": "10.0.0.9/24",
               "mac": "00:00:00:00:00:09", "x": 10, "y": 10}],
    "links": [{"a": "s9", "b": "h9", "port_a": 1, "port_b": 1,
               "bw": 10.0, "delay_ms": 1.0, "loss": 0.0}],
}


class SpecsApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.base = os.path.join(self.dir, "base.json")
        self.other = os.path.join(self.dir, "other.json")
        self._write(self.base, BASE_SPEC)
        self._write(self.other, OTHER_SPEC)
        with open(os.path.join(self.dir, "bad.json"), "w", encoding="utf-8") as handle:
            handle.write("{not json")
        with open(os.path.join(self.dir, "invalid.json"), "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "name": "bad", "switches": [],
                       "hosts": [], "links": []}, handle)
        with open(os.path.join(self.dir, ".hidden.json"), "w", encoding="utf-8") as handle:
            json.dump(OTHER_SPEC, handle)
        os.mkdir(os.path.join(self.dir, "sub.json"))
        with open(os.path.join(self.dir, "big.json"), "wb") as handle:
            handle.write(b"{" + b"x" * (ts.MAX_SPEC_BYTES + 10))
        # 符号链接：库内指向 base，库外指向父目录文件
        os.symlink(self.base, os.path.join(self.dir, "link.json"))
        outside = os.path.join(os.path.dirname(self.dir), "outside-spec.json")
        with open(outside, "w", encoding="utf-8") as handle:
            json.dump(OTHER_SPEC, handle)
        self.addCleanup(lambda: os.path.exists(outside) and os.unlink(outside))
        os.symlink(outside, os.path.join(self.dir, "escape.json"))
        self.outside = outside

        self.service = ts.TopologyService(
            spec_path=self.base, spec_dir=self.dir, baseline_path=self.base)
        self.patches = [mock.patch.object(ts, "_service", self.service)]
        for patch in self.patches:
            patch.start()
        import app as flask_app
        flask_app._reset_apply_registry()
        self.app = flask_app
        self.client = flask_app.app.test_client()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        self.tmp.cleanup()

    @staticmethod
    def _write(path, payload):
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)

    def _names(self):
        return sorted(name for name in os.listdir(self.dir)
                      if name.startswith("custom_"))

    # ------------------------------------------------------------ 列表
    def test_list_marks_active_baseline_and_invalid(self):
        data = self.client.get("/api/specs").get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["dir"], os.path.realpath(self.dir))
        self.assertEqual(data["active"]["file"], "base.json")
        self.assertEqual(data["baseline"]["file"], "base.json")
        names = {item["file"]: item for item in data["files"]}
        self.assertTrue(names["base.json"]["active"])
        self.assertTrue(names["base.json"]["baseline"])
        self.assertEqual(names["base.json"]["summary"],
                         {"n_switches": 1, "n_hosts": 1, "n_links": 1})
        self.assertFalse(names["other.json"]["active"])
        self.assertTrue(names["other.json"]["deletable"])
        self.assertFalse(names["bad.json"]["valid"])
        self.assertTrue(names["bad.json"]["error"])
        self.assertFalse(names["invalid.json"]["valid"])
        self.assertFalse(names["big.json"]["valid"])
        self.assertIn("上限", names["big.json"]["error"])
        self.assertNotIn("link.json", names)
        self.assertNotIn("escape.json", names)
        self.assertNotIn(".hidden.json", names)
        self.assertNotIn("sub.json", names)
        self.assertEqual(data["files"][0]["file"], "base.json")

    def test_spec_info(self):
        data = self.client.get("/api/specs/other.json").get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["info"]["name"], "other")
        self.assertIn("abs_path", data["info"])

    # ------------------------------------------------------------ 路径安全
    def test_bad_names_rejected(self):
        for name in ("../outside-spec.json", "/etc/passwd", "a/b.json",
                     ".hidden.json", "bad.txt", ".."):
            resp = self.client.post("/api/specs/load", json={"file": name})
            self.assertEqual(resp.status_code, 400, name)
            self.assertEqual(resp.get_json()["error"], "bad_spec_name")
        resp = self.client.post("/api/specs/load", json={"file": ""})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "missing_file")

    def test_symlink_rejected(self):
        resp = self.client.post("/api/specs/load", json={"file": "link.json"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "spec_file_unsafe")
        # 指向库外的符号链接在 realpath 校验阶段就会被拒绝。
        resp = self.client.post("/api/specs/load", json={"file": "escape.json"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "bad_spec_name")

    def test_directory_rejected(self):
        resp = self.client.post("/api/specs/load", json={"file": "sub.json"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "spec_file_unsafe")

    def test_missing_and_invalid(self):
        resp = self.client.post("/api/specs/load", json={"file": "ghost.json"})
        self.assertEqual(resp.status_code, 404)
        resp = self.client.post("/api/specs/load", json={"file": "bad.json"})
        self.assertEqual(resp.status_code, 422)
        resp = self.client.post("/api/specs/load", json={"file": "big.json"})
        self.assertEqual(resp.status_code, 413)

    def test_load_ok(self):
        data = self.client.post("/api/specs/load",
                                json={"file": "other.json"}).get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["spec"]["name"], "other")
        self.assertEqual(data["file"], "other.json")
        self.assertIn("sha256", data["info"])

    # ------------------------------------------------------------ 新增 / 复制
    def test_save_creates_custom_and_keeps_originals(self):
        with open(self.other, "rb") as handle:
            before = handle.read()
        resp = self.client.post("/api/specs/save",
                                json={"spec": OTHER_SPEC, "name": "my-topo"})
        self.assertEqual(resp.status_code, 201)
        data = resp.get_json()
        self.assertTrue(data["file"].startswith("custom_my-topo-"))
        self.assertTrue(data["file"].endswith(".json"))
        self.assertEqual(len(self._names()), 1)
        with open(self.other, "rb") as handle:
            self.assertEqual(handle.read(), before)

    def test_save_never_overwrites(self):
        fixed = "20261112-120000-000001"
        with mock.patch.object(ts.time, "strftime", return_value=fixed), \
                mock.patch.object(ts.time, "time", return_value=0.000001):
            first = self.client.post("/api/specs/save",
                                     json={"spec": OTHER_SPEC, "name": "same"})
            second = self.client.post("/api/specs/save",
                                      json={"spec": OTHER_SPEC, "name": "same"})
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        one, two = first.get_json()["file"], second.get_json()["file"]
        self.assertNotEqual(one, two)
        self.assertTrue(two.startswith("custom_same-"))
        self.assertTrue(two.endswith("-2.json"))
        with open(os.path.join(self.dir, one), "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["name"], "other")

    def test_save_chinese_name_falls_back(self):
        data = self.client.post("/api/specs/save",
                                json={"spec": OTHER_SPEC, "name": "拓扑"}).get_json()
        self.assertTrue(data["file"].startswith("custom_topology-"))

    def test_save_invalid_spec(self):
        resp = self.client.post("/api/specs/save",
                                json={"spec": {"switches": [], "hosts": [],
                                               "links": []}})
        self.assertEqual(resp.status_code, 422)
        self.assertEqual(self._names(), [])

    def test_copy(self):
        with open(self.other, "rb") as handle:
            before = handle.read()
        resp = self.client.post("/api/specs/copy", json={"file": "other.json"})
        self.assertEqual(resp.status_code, 201)
        data = resp.get_json()
        self.assertTrue(data["file"].startswith("custom_other-copy-"))
        with open(self.other, "rb") as handle:
            self.assertEqual(handle.read(), before)
        self.assertEqual(self.service.active_path, os.path.realpath(self.base))

    # ------------------------------------------------------------ 删除 / 下载
    def test_delete_regular_file(self):
        resp = self.client.delete("/api/specs/other.json")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(os.path.exists(self.other))

    def test_delete_active_rejected(self):
        resp = self.client.delete("/api/specs/base.json")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.get_json()["error"], "spec_active")
        self.assertTrue(os.path.exists(self.base))

    def test_delete_baseline_rejected(self):
        self.service._active_path = os.path.realpath(self.other)
        resp = self.client.delete("/api/specs/base.json")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.get_json()["error"], "spec_baseline")
        self.assertTrue(os.path.exists(self.base))

    def test_download_bytes(self):
        resp = self.client.get("/api/specs/download/other.json")
        self.assertEqual(resp.status_code, 200)
        with open(self.other, "rb") as handle:
            self.assertEqual(resp.data, handle.read())
        self.assertIn("attachment", resp.headers["Content-Disposition"])
        resp = self.client.get("/api/specs/download/.hidden.json")
        self.assertEqual(resp.status_code, 400)
        resp = self.client.get("/api/specs/download/escape.json")
        self.assertEqual(resp.status_code, 400)

    # ------------------------------------------------------------ /api/spec
    def test_api_spec_has_library_fields(self):
        data = self.client.get("/api/spec").get_json()
        self.assertEqual(data["file"], "base.json")
        self.assertEqual(data["abs_path"], os.path.realpath(self.base))
        self.assertEqual(data["spec_dir"], os.path.realpath(self.dir))
        self.assertEqual(data["source"], "baseline")
        self.assertTrue(data["rel_path"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
