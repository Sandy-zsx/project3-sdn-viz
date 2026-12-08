#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P3 控制器 REST 适配层（只读透传，不做 Mock）。

浏览器只访问 Flask；Flask 通过本模块调用 P3 Ryu :8080。
P3 的错误体 `{ok:false,error,message}` 原样保留，连接/超时映射为
502/504，方便前端统一处理。
"""
import requests

import config


class P3Error(Exception):
    def __init__(self, message, status=502, code="p3_unavailable"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def _request(method, path, params=None, body=None, timeout=None):
    url = config.P3_REST + path
    try:
        resp = requests.request(
            method, url, params=params, json=body,
            timeout=config.P3_TIMEOUT if timeout is None else timeout)
    except requests.Timeout:
        raise P3Error("P3 控制器超时：%s" % path, 504, "p3_timeout")
    except (requests.ConnectionError, OSError) as exc:
        raise P3Error("P3 控制器不可达：%s" % exc, 502, "p3_unavailable")

    try:
        data = resp.json()
    except ValueError:
        raise P3Error("P3 返回非 JSON（HTTP %d）" % resp.status_code,
                      502, "p3_bad_response")

    if resp.status_code >= 400:
        if isinstance(data, dict) and data.get("error"):
            raise P3Error(
                data.get("message") or data.get("error"),
                resp.status_code, data.get("error"))
        raise P3Error("P3 请求失败（HTTP %d）" % resp.status_code,
                      resp.status_code, "p3_error")
    return data


def health():
    return _request("GET", "/api/health", timeout=2.0)


def topology():
    return _request("GET", "/api/topology", timeout=3.0)


def algo_status():
    return _request("GET", "/api/algo/status", timeout=2.0)


def algo_switch(strategy):
    return _request("POST", "/api/algo/switch",
                    body={"strategy": strategy}, timeout=5.0)


def traffic_status():
    return _request("GET", "/api/traffic/status", timeout=3.0)


def traffic_start(body):
    return _request("POST", "/api/traffic/start", body=body, timeout=8.0)


def traffic_stop():
    # P3 代理超时 2s；stop 可能先返回 503 而引擎仍在清理，前端应轮询 status。
    return _request("POST", "/api/traffic/stop", body={}, timeout=8.0)


def metrics_history(limit=60):
    return _request("GET", "/api/metrics/history",
                    params={"limit": int(limit)}, timeout=3.0)


def metrics_current():
    return _request("GET", "/api/metrics/current", timeout=2.0)


def scenarios():
    return _request("GET", "/api/experiments/scenarios", timeout=3.0)


def scenario(scenario_id):
    return _request("GET", "/api/experiments/scenarios/%s" % scenario_id,
                    timeout=3.0)
