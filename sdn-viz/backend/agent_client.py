#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Mininet 控制代理客户端。"""
import requests

import config


class AgentError(Exception):
    def __init__(self, message, status=502, code="agent_error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def _request(method, path, timeout=None, body=None):
    url = config.AGENT_BASE + path
    try:
        resp = requests.request(
            method, url, json=body,
            timeout=timeout if timeout is not None else config.AGENT_TIMEOUT,
        )
    except requests.Timeout:
        raise AgentError("控制代理请求超时：%s" % path, 504, "agent_timeout")
    except (requests.ConnectionError, OSError) as exc:
        raise AgentError("控制代理不可达（%s）：%s" % (config.AGENT_BASE, exc),
                         502, "agent_unreachable")
    if not resp.ok:
        try:
            payload = resp.json()
            message = payload.get("message") or payload.get("error") or resp.text
        except ValueError:
            message = resp.text
        raise AgentError("控制代理返回 HTTP %d：%s"
                         % (resp.status_code, str(message).strip()[:300]),
                         resp.status_code, "agent_http_error")
    if not resp.content:
        return {}
    try:
        return resp.json()
    except ValueError:
        raise AgentError("控制代理返回的不是 JSON：%s" % path,
                         502, "agent_bad_json")


def get_health():
    return _request("GET", "/health", timeout=2)


def get_hosts():
    data = _request("GET", "/hosts", timeout=3)
    hosts = data.get("hosts") if isinstance(data, dict) else data
    return hosts if isinstance(hosts, list) else []


def get_spec():
    return _request("GET", "/spec", timeout=5)


def validate_p3(allow_non_baseline=False):
    # ping h1↔h4 + P3 health 轮询，给足时间但不至于卡住页面
    path = "/p3/validate"
    if allow_non_baseline:
        path += "?allow_non_baseline=1"
    return _request("GET", path, timeout=12)


def apply_topology(spec):
    return _request("POST", "/topology/apply", body={"spec": spec})


def get_apply_job(job_id):
    return _request("GET", "/topology/apply/%s" % job_id, timeout=5)


def reset_topology():
    return _request("POST", "/topology/reset", body={})
