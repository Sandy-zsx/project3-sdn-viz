#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M5 现场验收：真实单流下利用率上升、停流后回落（M5-05 ~ M5-07）。

前置：

1. Ryu（8080）+ ``topo/run_project3.py --no-cli`` 已启动；
2. 引擎在线、拓扑 16 交换机 / 24 交换机链路 / 4 主机。

脚本用 trace 模式只发一条 h1→h4 的 8Mbps / 10s 真实 iperf 流，
每 1s 采样 ``/api/metrics/current``，结束后继续观察 15s，断言
max_util 先升后降，并检查拓扑里 28 条链路（含 4 条主机链路）都有
utilization/rx_bps/tx_bps 字段。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request

DEFAULT_BASE = "http://127.0.0.1:8080"
FLOW_ID = "m5flow01"


def http_json(base, method, path, body=None, timeout=5.0):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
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

    def note(self, message):
        print("NOTE %s" % message)


def iperf_count():
    result = subprocess.run(["pgrep", "-c", "iperf"],
                            capture_output=True, text=True)
    try:
        return int(result.stdout.strip() or 0)
    except ValueError:
        return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="M5 单流利用率验收")
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--duration", type=float, default=25.0)
    args = parser.parse_args(argv)

    c = Checker()
    try:
        status, health = http_json(args.base, "GET", "/api/health")
    except (urllib.error.URLError, OSError) as exc:
        print("FAIL 控制器 %s 不可达：%s" % (args.base, exc))
        return 2
    topo = health.get("topology", {}) if status == 200 else {}
    c.check(status == 200 and topo.get("ready")
            and topo.get("switches") == 16 and topo.get("hosts") == 4,
            "拓扑就绪（16 交换机 / 4 主机）", health)
    if c.failures:
        return 1

    # ---- M5-05：拓扑链路字段 ----
    status, snapshot = http_json(args.base, "GET", "/api/topology")
    links = snapshot.get("links", []) if status == 200 else []
    switch_links = [l for l in links if l.get("type") == "switch"]
    host_links = [l for l in links if l.get("type") == "host"]
    c.check(status == 200 and len(switch_links) == 24
            and len(host_links) == 4,
            "拓扑 24 条交换机链路 + 4 条主机链路", len(links))
    missing = [l.get("id") for l in links
               if not all(k in l for k in
                          ("utilization", "rx_bps", "tx_bps",
                           "capacity_mbps"))]
    c.check(not missing, "每条链路都有 utilization/rx_bps/tx_bps",
            missing[:5])
    c.check(isinstance(snapshot.get("meta", {}).get("max_utilization"),
                       (int, float)),
            "meta.max_utilization 是数值",
            snapshot.get("meta", {}))
    c.check(isinstance(snapshot.get("meta", {}).get("avg_utilization"),
                       (int, float)),
            "meta.avg_utilization 是数值",
            snapshot.get("meta", {}))
    bad = [l.get("id") for l in links
           if float(l.get("utilization", 0)) < 0]
    c.check(not bad, "utilization 非负（允许 >100）", bad[:5])

    # ---- 启动单条真实流 ----
    try:
        status, engine_status = http_json(
            args.base, "GET", "/api/traffic/status")
    except (urllib.error.URLError, OSError) as exc:
        print("FAIL 控制器不可达：%s" % exc)
        return 1
    c.check(status == 200 and engine_status.get("ok"),
            "流量引擎在线（否则先启动 topo/run_project3.py）",
            engine_status)
    if status != 200:
        return 1
    http_json(args.base, "POST", "/api/traffic/stop", {})
    deadline = time.time() + 10.0
    while time.time() < deadline:
        _status, engine_status = http_json(
            args.base, "GET", "/api/traffic/status")
        if (engine_status.get("running") is False
                and engine_status.get("stopping") is False
                and engine_status.get("active_flows") == 0):
            break
        time.sleep(0.5)
    options = {
        "profile": "small",
        "seed": 20261118,
        "trace": {"flows": [{
            "id": FLOW_ID,
            "t": 0,
            "src": "h1",
            "dst": "h4",
            "rate_mbps": 8.0,
            "duration_s": 10.0,
        }]},
    }
    status, body = http_json(args.base, "POST", "/api/traffic/start",
                             options)
    c.check(status == 200 and body.get("ok"),
            "trace 模式启动单条 h1→h4 8Mbps/10s", body)
    if status != 200:
        return 1

    started = False
    status_body = {}
    deadline = time.time() + 10.0
    while time.time() < deadline:
        _status, status_body = http_json(
            args.base, "GET", "/api/traffic/status")
        if status_body.get("totals", {}).get("started", 0) >= 1:
            started = True
            break
        time.sleep(0.5)
    c.check(started, "引擎已启动 1 条真实 iperf 流", status_body)

    # ---- 采样 25s：10s 流 + 15s 衰减 ----
    values = []
    peak = 0.0
    peak_index = 0
    deadline = time.time() + args.duration
    while time.time() < deadline:
        status, current = http_json(args.base, "GET",
                                    "/api/metrics/current")
        if status == 200:
            value = float(current.get("max_utilization", 0.0))
            values.append(value)
            if value > peak:
                peak = value
                peak_index = len(values) - 1
        time.sleep(1.0)

    final = values[-1] if values else 0.0
    c.note("采样 %d 点：peak=%.1f%% @ #%d，final=%.1f%%"
           % (len(values), peak, peak_index, final))
    c.check(peak >= 5.0, "单流期间 max_util 明显 > 0（峰值 %.1f%%）" % peak,
            values)
    c.check(final <= max(3.0, peak * 0.20),
            "停流后利用率回落（final %.1f%% <= max(3%%, peak*20%%)）"
            % final, values[-5:])
    after_peak = values[peak_index:]
    c.check(bool(after_peak) and min(after_peak) < peak * 0.5,
            "曲线先升后降，不是单调增长", after_peak)
    c.check(len(set(round(v, 3) for v in values)) >= 3,
            "利用率曲线不是一条直线", values)

    # ---- M5-06：历史环 ----
    status, history = http_json(
        args.base, "GET", "/api/metrics/history?limit=10")
    samples = history.get("samples", []) if status == 200 else []
    c.check(status == 200 and 0 < len(samples) <= 10,
            "/api/metrics/history?limit=10 返回 1..10 个点",
            {"count": len(samples)})
    required = ("time", "ts", "max_util", "avg_util", "strategy",
                "active_flows")
    c.check(all(all(key in point for key in required)
                for point in samples),
            "历史点字段完整", samples[:1])
    c.check(history.get("interval_s") == 2.0,
            "history.interval_s=2.0", history.get("interval_s"))

    status, huge = http_json(
        args.base, "GET", "/api/metrics/history?limit=99999")
    c.check(status == 200 and len(huge.get("samples", [])) >= len(samples),
            "limit=99999 安全截断", huge.get("count"))
    status, zero = http_json(
        args.base, "GET", "/api/metrics/history?limit=0")
    c.check(status == 200 and zero.get("count") == 0,
            "limit=0 返回空列表", zero.get("count"))

    # ---- 清理 ----
    http_json(args.base, "POST", "/api/traffic/stop", {}, timeout=10.0)
    deadline = time.time() + 15.0
    while time.time() < deadline:
        _status, status_body = http_json(
            args.base, "GET", "/api/traffic/status")
        if (status_body.get("running") is False
                and status_body.get("stopping") is False
                and status_body.get("active_flows") == 0):
            break
        time.sleep(0.5)
    status, algo = http_json(args.base, "GET", "/api/algo/status")
    c.check(status == 200 and algo.get("active_flows") == 0,
            "stop 后控制器 active_flows=0", algo)
    c.check(iperf_count() == 0, "stop 后没有 iperf 进程", iperf_count())

    print("\n%s" % ("ALL M5 LIVE CHECKS PASSED"
                    if not c.failures else
                    "M5 LIVE CHECKS FAILED: %d 项" % len(c.failures)))
    return 0 if not c.failures else 1


if __name__ == "__main__":
    sys.exit(main())
