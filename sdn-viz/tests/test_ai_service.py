#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DeepSeek 生成拓扑的单元测试：全部使用假 HTTP 响应，不访问外网。"""
import json
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config  # noqa: E402
from backend import ai_service  # noqa: E402

GOOD_SPEC = {
    "version": 1,
    "name": "ring3",
    "switches": [
        {"name": "s1", "dpid": 1, "x": 100, "y": 100},
        {"name": "s2", "dpid": 2, "x": 300, "y": 100},
        {"name": "s3", "dpid": 3, "x": 200, "y": 300},
    ],
    "hosts": [
        {"name": "h1", "ip": "10.0.0.1/24", "mac": "00:00:00:00:00:01",
         "x": 20, "y": 20},
        {"name": "h2", "ip": "10.0.0.2/24", "mac": "00:00:00:00:00:02",
         "x": 400, "y": 20},
        {"name": "h3", "ip": "10.0.0.3/24", "mac": "00:00:00:00:00:03",
         "x": 380, "y": 380},
    ],
    "links": [
        {"a": "s1", "b": "s2", "port_a": 1, "port_b": 1,
         "bw": 100, "delay_ms": 2, "loss": 0},
        {"a": "s2", "b": "s3", "port_a": 2, "port_b": 1,
         "bw": 100, "delay_ms": 2, "loss": 0},
        {"a": "s3", "b": "s1", "port_a": 2, "port_b": 2,
         "bw": 100, "delay_ms": 2, "loss": 0},
        {"a": "h1", "b": "s1", "port_a": 1, "port_b": 3,
         "bw": 100, "delay_ms": 2, "loss": 0},
        {"a": "h2", "b": "s2", "port_a": 1, "port_b": 3,
         "bw": 100, "delay_ms": 2, "loss": 0},
        {"a": "h3", "b": "s3", "port_a": 1, "port_b": 3,
         "bw": 100, "delay_ms": 2, "loss": 0},
    ],
}

BAD_SPEC = {"version": 1, "name": "bad", "switches": [], "hosts": [],
            "links": []}


class FakeResp:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code = status
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


def chat_payload(content, usage=None):
    return {
        "choices": [{"message": {"content": content}}],
        "usage": usage or {"prompt_tokens": 10, "completion_tokens": 20,
                           "total_tokens": 30},
    }


class AiServiceTest(unittest.TestCase):
    def setUp(self):
        self.patches = [
            mock.patch.object(config, "DEEPSEEK_API_KEY", ""),
            mock.patch.object(config, "DEEPSEEK_BASE", "https://api.deepseek.com"),
            mock.patch.object(config, "DEEPSEEK_MODEL", "deepseek-chat"),
            mock.patch.object(config, "DEEPSEEK_TIMEOUT", 5.0),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()

    def test_status_no_key_does_not_leak(self):
        data = ai_service.status()
        self.assertFalse(data["configured"])
        self.assertNotIn("key", json.dumps(data).lower())

    def test_status_configured_does_not_leak_key(self):
        config.DEEPSEEK_API_KEY = "sk-test-secret"
        data = ai_service.status()
        self.assertTrue(data["configured"])
        self.assertEqual(set(data), {"configured", "model", "base"})
        self.assertEqual(data["model"], "deepseek-chat")
        self.assertEqual(data["base"], "https://api.deepseek.com")
        blob = json.dumps(data)
        self.assertNotIn("sk-test-secret", blob)
        self.assertNotIn("api_key", blob.lower())

    def test_ai_summary_hides_key(self):
        config.DEEPSEEK_API_KEY = "sk-test-secret"
        line = config.ai_summary()
        self.assertIn("已配置", line)
        self.assertIn("deepseek-chat", line)
        self.assertNotIn("sk-test-secret", line)
        config.DEEPSEEK_API_KEY = ""
        line = config.ai_summary()
        self.assertIn("未配置", line)
        self.assertNotIn("sk-test-secret", line)

    def test_generate_without_key(self):
        with self.assertRaises(ai_service.AiError) as ctx:
            ai_service.generate("两台交换机")
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(ctx.exception.code, "deepseek_not_configured")

    def test_generate_valid_json(self):
        config.DEEPSEEK_API_KEY = "sk-test-secret"
        response = FakeResp(payload=chat_payload(json.dumps(GOOD_SPEC)))
        with mock.patch.object(ai_service.requests, "post",
                               return_value=response) as post:
            result = ai_service.generate("三台交换机环形")
        self.assertTrue(result["ok"])
        self.assertEqual(result["source"], "deepseek")
        self.assertFalse(result["repaired"])
        self.assertEqual(len(result["spec"]["switches"]), 3)
        self.assertEqual(len(result["spec"]["links"]), 6)
        self.assertEqual(result["usage"]["total_tokens"], 30)
        called = post.call_args.kwargs
        self.assertEqual(called["headers"]["Authorization"],
                         "Bearer sk-test-secret")
        self.assertEqual(called["json"]["temperature"], 0.2)
        self.assertEqual(called["json"]["response_format"],
                         {"type": "json_object"})

    def test_generate_fenced_json(self):
        config.DEEPSEEK_API_KEY = "sk-test-secret"
        content = "```json\n%s\n```" % json.dumps(GOOD_SPEC)
        with mock.patch.object(ai_service.requests, "post",
                               return_value=FakeResp(
                                   payload=chat_payload(content))):
            result = ai_service.generate("带围栏的输出")
        self.assertEqual(result["spec"]["name"], "ring3")

    def test_invalid_then_repaired(self):
        config.DEEPSEEK_API_KEY = "sk-test-secret"
        responses = [
            FakeResp(payload=chat_payload(json.dumps(BAD_SPEC))),
            FakeResp(payload=chat_payload(json.dumps(GOOD_SPEC))),
        ]
        with mock.patch.object(ai_service.requests, "post",
                               side_effect=responses) as post:
            result = ai_service.generate("先坏后好")
        self.assertTrue(result["repaired"])
        self.assertEqual(post.call_count, 2)
        self.assertEqual(result["spec"]["name"], "ring3")

    def test_invalid_twice_is_422(self):
        config.DEEPSEEK_API_KEY = "sk-test-secret"
        responses = [
            FakeResp(payload=chat_payload(json.dumps(BAD_SPEC))),
            FakeResp(payload=chat_payload(json.dumps(BAD_SPEC))),
        ]
        with mock.patch.object(ai_service.requests, "post",
                               side_effect=responses):
            with self.assertRaises(ai_service.AiError) as ctx:
                ai_service.generate("一直坏")
        self.assertEqual(ctx.exception.status, 422)
        self.assertEqual(ctx.exception.code, "ai_invalid_topology")

    def test_timeout(self):
        import requests
        config.DEEPSEEK_API_KEY = "sk-test-secret"
        with mock.patch.object(ai_service.requests, "post",
                               side_effect=requests.Timeout()):
            with self.assertRaises(ai_service.AiError) as ctx:
                ai_service.generate("超时")
        self.assertEqual(ctx.exception.status, 504)

    def test_http_error_does_not_leak_key(self):
        config.DEEPSEEK_API_KEY = "sk-test-secret"
        response = FakeResp(status=401, payload={
            "error": {"message": "invalid api key"}})
        with mock.patch.object(ai_service.requests, "post",
                               return_value=response):
            with self.assertRaises(ai_service.AiError) as ctx:
                ai_service.generate("鉴权失败")
        self.assertNotIn("sk-test-secret", ctx.exception.message)
        self.assertEqual(ctx.exception.status, 502)

    def test_non_json_model_output_retries(self):
        config.DEEPSEEK_API_KEY = "sk-test-secret"
        responses = [
            FakeResp(payload=chat_payload("这不是 JSON")),
            FakeResp(payload=chat_payload(json.dumps(GOOD_SPEC))),
        ]
        with mock.patch.object(ai_service.requests, "post",
                               side_effect=responses):
            result = ai_service.generate("非 JSON 输出")
        self.assertTrue(result["repaired"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
