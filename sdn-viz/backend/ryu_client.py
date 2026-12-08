#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ryu REST 客户端。只做 HTTP 与错误归一化，不掺杂拓扑语义。"""
import json

import requests

import config


class RyuError(Exception):
    def __init__(self, message, status=502, code="ryu_error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def _request(method, path, timeout=None, body=None, expect_json=True):
    url = config.RYU_BASE + path
    try:
        resp = requests.request(
            method, url, json=body,
            timeout=timeout if timeout is not None else config.RYU_TIMEOUT,
        )
    except requests.Timeout:
        raise RyuError("Ryu 请求超时：%s" % path, 504, "ryu_timeout")
    except (requests.ConnectionError, OSError) as exc:
        raise RyuError("Ryu 不可达（%s）：%s" % (config.RYU_BASE, exc),
                       502, "ryu_unreachable")
    if resp.status_code == 404:
        raise RyuError("Ryu 没有该接口：%s" % path, 404, "ryu_not_found")
    if not resp.ok:
        detail = resp.text.strip()[:300]
        raise RyuError("Ryu 返回 HTTP %d：%s" % (resp.status_code, detail),
                       resp.status_code if resp.status_code >= 400 else 502,
                       "ryu_http_error")
    # ofctl_rest 的 command_method 成功时返回 200 + 空 body，不能当 JSON 解析。
    if not expect_json or not resp.content or resp.status_code == 204:
        return {"ok": True, "status": resp.status_code}
    try:
        return resp.json()
    except ValueError:
        raise RyuError("Ryu 返回的不是 JSON：%s" % path, 502, "ryu_bad_json")


def get_topology():
    return _request("GET", "/topology")


def get_switches():
    data = _request("GET", "/stats/switches")
    if not isinstance(data, list):
        raise RyuError("Ryu /stats/switches 返回格式异常", 502, "ryu_bad_json")
    return data


def get_flow(dpid, timeout=None):
    return _request("GET", "/stats/flow/%s" % dpid, timeout=timeout)


def add_flow(dpid, match, actions, priority=100, cookie=0xD20D,
             idle_timeout=30):
    """装一条流。ofctl_rest 成功时返回 200 + 空 body。"""
    body = {
        "dpid": int(dpid),
        "cookie": int(cookie),
        "cookie_mask": 0,
        "priority": int(priority),
        "idle_timeout": int(idle_timeout),
        "match": match,
        "actions": actions,
    }
    return _request("POST", "/stats/flowentry/add", body=body,
                    expect_json=False)


def delete_flow(dpid, cookie=0xD20D, match=None,
                cookie_mask=0xFFFFFFFFFFFFFFFF):
    """按 cookie + 可选 match 删除某台交换机上的流。

    POST /stats/flowentry/delete 与 add 一样，body 必须带 dpid；成功时
    返回空 body。不要用 /stats/flowentry/clear/{dpid}（会清空整张表）。
    """
    body = {
        "dpid": int(dpid),
        "cookie": int(cookie),
        "cookie_mask": int(cookie_mask),
    }
    if match:
        body["match"] = match
    return _request("POST", "/stats/flowentry/delete", body=body,
                    expect_json=False)


def clear_flows(dpid):
    return _request("DELETE", "/stats/flowentry/clear/%s" % dpid,
                    expect_json=False)


def get_check():
    return _request("GET", "/check", timeout=10)


# ---------------------------------------------------------------- P3 预留
def p3_not_available(*_args, **_kwargs):
    raise RyuError("P3 控制器尚未接入该接口", 501, "p3_not_available")


def get_p3_topology():
    """P3 就绪后改为 GET /p3/topology（复合权重、MST、断边状态）。"""
    return p3_not_available()


def compute_mst():
    """P3 就绪后改为 POST /p3/mst。"""
    return p3_not_available()


def start_broadcast():
    """P3 就绪后改为 POST /broadcast/start。"""
    return p3_not_available()
