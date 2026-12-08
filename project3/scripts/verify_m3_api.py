#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M3 现场验收：真实 Ryu + Mininet 下的 /api/route / DELETE / 默认流。

前置（顺序不能反）：

1. ``sudo mn -c``（会 killall ryu-manager，所以要先清理）
2. 启动 Ryu（含 ``ryu.app.ofctl_rest``）
3. 启动 Mininet 拓扑，等 ``pingall`` 成功、控制器日志出现“拓扑已静默”
4. 本脚本以普通用户运行：

   /opt/ryu-venv/bin/python scripts/verify_m3_api.py

脚本只通过 HTTP 验证，不 Mock；任何一步失败都会打印实际响应并退出 1。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

DEFAULT_BASE = "http://127.0.0.1:8080"
FLOW_ID = "m3live01"


def http(base, method, path, body=None, timeout=5.0):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers,
                                 method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"raw": raw}


class Checker(object):
    def __init__(self):
        self.failures = []

    def check(self, condition, message, detail=""):
        if condition:
            print("PASS %s" % message)
            return True
        print("FAIL %s%s" % (message, ("：" + str(detail)) if detail else ""))
        self.failures.append(message)
        return False


def wait_ready(base, checker, timeout_s):
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        try:
            status, body = http(base, "GET", "/api/health")
            last = (status, body)
            topo = body.get("topology", {})
            if status == 200 and topo.get("ready"):
                return body
        except (urllib.error.URLError, OSError) as exc:
            last = exc
        time.sleep(1.0)
    checker.check(False, "拓扑在 %.0fs 内就绪" % timeout_s, last)
    return None


def flow_entries(stats_body, dpid=1):
    """``/stats/flow/<dpid>`` 的响应是 ``{"1": [flow, ...]}``。"""
    data = stats_body.get(str(dpid), stats_body.get(dpid, []))
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        flows = data.get("flows", [])
        return flows if isinstance(flows, list) else []
    return []


def main(argv=None):
    parser = argparse.ArgumentParser(description="M3 现场 HTTP 验收")
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--flow-id", default=FLOW_ID)
    args = parser.parse_args(argv)

    c = Checker()
    health = wait_ready(args.base, c, args.timeout)
    if health is None:
        return 1
    topo = health["topology"]
    c.check(topo.get("switches") == 16 and topo.get("switch_links") == 24,
            "拓扑 16 交换机 / 24 链路", topo)
    c.check(topo.get("hosts") == 4, "发现 4 台主机", topo)

    status, body = http(args.base, "GET", "/api/algo/status")
    c.check(status == 200 and body.get("strategy") in ("spf", "mst", "custom"),
            "/api/algo/status 返回当前策略", body)
    c.check(body.get("default_flows_installed") == 64,
            "默认目的流 64 条（4 目的 × 16 交换机）", body)

    # 上一次验收可能中途失败留下同名 flow_id；先清掉，404 也表示没有残留。
    status, stale = http(args.base, "DELETE",
                         "/api/route/%s" % args.flow_id)
    c.check(status in (200, 404), "清理旧验收流（无残留）",
            {"status": status, "body": stale})

    # 保证从 spf 开始，避免上一次手工切换影响路径预期。
    status, body = http(args.base, "POST", "/api/algo/switch",
                        {"strategy": "spf"})
    c.check(status == 200 and body.get("strategy") == "spf",
            "/api/algo/switch spf", body)

    status, route = http(args.base, "POST", "/api/route", {
        "src": "h1", "dst": "h4", "rate_mbps": 5.0,
        "duration_s": 10.0, "flow_id": args.flow_id,
    })
    c.check(status == 200 and route.get("ok"), "POST /api/route h1->h4",
            route)
    if status == 200 and route.get("ok"):
        c.check(route.get("path", [None])[0] == "h1"
                and route.get("path", [None])[-1] == "h4",
                "路径端点为 h1/h4", route.get("path"))
        c.check(route.get("flows_installed") == len(route.get("switch_path", [])),
                "每台交换机一条数据流",
                {"installed": route.get("flows_installed"),
                 "switches": route.get("switch_path")})
        c.check(int(route.get("cookie", "0x0"), 16) >> 16
                == 0x3B00, "数据流 cookie 落在 0x3B00xxxx", route.get("cookie"))

        status, algo = http(args.base, "GET", "/api/algo/status")
        c.check(status == 200 and algo.get("active_flows", 0) >= 1,
                "active_flows >= 1", algo)

        status, stats = http(args.base, "GET", "/stats/flow/1")
        entries = flow_entries(stats)
        data_rules = [f for f in entries
                      if f.get("priority") == 200
                      and f.get("cookie") == int(route["cookie"], 16)]
        default_rules = [f for f in entries if f.get("priority") == 100]
        c.check(status == 200 and len(data_rules) == 1,
                "/stats/flow/1 可见 1 条 priority-200 数据流",
                {"status": status, "entries": entries})
        c.check(len(default_rules) >= 1,
                "/stats/flow/1 可见 priority-100 默认流",
                {"default_rule_count": len(default_rules)})
        if data_rules:
            match = data_rules[0].get("match", {})
            # ofctl_rest 用 OpenFlow 字段名 tp_dst；控制器 API 用 udp_dst。
            # 两者是同一个字段，值必须一致。
            observed_udp = match.get("udp_dst", match.get("tp_dst"))
            c.check(observed_udp == route.get("udp_dst"),
                    "数据流 match.udp_dst/tp_dst 与 API 返回一致",
                    {"match": match, "expected": route.get("udp_dst"),
                     "observed": observed_udp})

        status, deleted = http(args.base, "DELETE",
                               "/api/route/%s" % args.flow_id)
        c.check(status == 200 and deleted.get("removed", 0) >= 1,
                "DELETE /api/route/<flow_id>", deleted)
        status, algo = http(args.base, "GET", "/api/algo/status")
        c.check(status == 200 and algo.get("active_flows") == 0,
                "删除后 active_flows=0", algo)

    status, body = http(args.base, "POST", "/api/route", {
        "src": "h9", "dst": "h4"})
    c.check(status == 404 and body.get("error") == "host_not_found",
            "未知主机 404", {"status": status, "body": body})

    status, body = http(args.base, "POST", "/api/algo/switch",
                        {"strategy": "bad"})
    c.check(status == 400 and body.get("error") == "invalid_strategy",
            "非法策略 400", {"status": status, "body": body})

    print("\n%s" % ("ALL M3 LIVE CHECKS PASSED"
                    if not c.failures else
                    "M3 LIVE CHECKS FAILED: %d 项" % len(c.failures)))
    return 0 if not c.failures else 1


if __name__ == "__main__":
    sys.exit(main())
