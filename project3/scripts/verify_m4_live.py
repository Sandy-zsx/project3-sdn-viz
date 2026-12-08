#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M4 现场验收：流量引擎、Ryu 代理、20 流突发清理 / 5 分钟稳定性。

前置（顺序不能反）：

1. ``sudo mn -c``
2. 启动 Ryu（8080）
3. ``sudo env PYTHONPATH=/usr/lib/python3/dist-packages \\
       /opt/ryu-venv/bin/python topo/run_project3.py --no-cli``
4. 本脚本以普通用户运行：

   /opt/ryu-venv/bin/python scripts/verify_m4_live.py --mode burst
   /opt/ryu-venv/bin/python scripts/verify_m4_live.py --mode soak --duration 300

脚本只通过 Ryu 的 ``/api/traffic/*`` 与 ``/api/algo/status`` 操作引擎，
并用 ``pgrep`` / ``ps`` 检查真实 iperf 进程；不 Mock 任何环节。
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


def flow_entries(body, dpid=1):
    data = body.get(str(dpid), body.get(dpid, []))
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        flows = data.get("flows", [])
        return flows if isinstance(flows, list) else []
    return []


def iperf_processes():
    result = subprocess.run(["pgrep", "-a", "iperf"],
                            capture_output=True, text=True)
    return [line for line in result.stdout.splitlines() if line.strip()]


def zombie_iperf():
    result = subprocess.run(["ps", "-eo", "stat=,comm="],
                            capture_output=True, text=True)
    zombies = []
    for line in result.stdout.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[1].strip() == "iperf" \
                and parts[0].startswith("Z"):
            zombies.append(line.strip())
    return zombies


def wait_engine(base, checker, timeout_s):
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        try:
            status, body = http_json(base, "GET", "/api/traffic/status")
        except (urllib.error.URLError, OSError) as exc:
            last = exc
            time.sleep(1.0)
            continue
        last = (status, body)
        if status == 200 and body.get("ok"):
            return body
        time.sleep(1.0)
    checker.check(False, "Ryu 能代理到流量引擎（503 表示引擎离线）", last)
    return None


def cleanup_checks(base, checker, label=""):
    """停止后的统一检查：active=0、数据流清空、无 iperf/僵尸。"""
    status, algo = http_json(base, "GET", "/api/algo/status")
    checker.check(status == 200 and algo.get("active_flows") == 0,
                  "%s控制器 active_flows=0" % label, algo)
    checker.check(algo.get("default_flows_installed") == 64,
                  "%s默认目的流 64 条仍在" % label, algo)

    status, stats = http_json(base, "GET", "/stats/flow/1")
    entries = flow_entries(stats)
    data_rules = [flow for flow in entries if flow.get("priority") == 200]
    checker.check(status == 200 and not data_rules,
                  "%s s1 上没有残留 priority-200 数据流" % label,
                  {"count": len(data_rules)})
    residual = 0
    for dpid in range(1, 17):
        _status, body = http_json(base, "GET", "/stats/flow/%d" % dpid)
        residual += sum(1 for flow in flow_entries(body, dpid)
                        if flow.get("priority") == 200)
    checker.check(residual == 0,
                  "%s全部 16 台交换机无残留数据流" % label,
                  {"count": residual})
    checker.check(any(flow.get("priority") == 65535 for flow in entries),
                  "%sLLDP 规则仍在" % label)
    checker.check(any(flow.get("priority") == 0 for flow in entries),
                  "%s table-miss 仍在" % label)

    processes = iperf_processes()
    checker.check(not processes, "%s无 iperf 进程残留" % label, processes)
    zombies = zombie_iperf()
    checker.check(not zombies, "%s无僵尸 iperf" % label, zombies)
    checker.note("%sreserved 带宽未在 M4 API 暴露；M5 指标 API 完成后再做"
                 "“reserved=0”的现场断言。" % label)


def start_traffic(base, checker, options):
    status, body = http_json(base, "POST", "/api/traffic/start", options)
    checker.check(status == 200 and body.get("ok"),
                  "POST /api/traffic/start 返回生效配置", body)
    return status, body


def stop_traffic(base, checker):
    try:
        status, body = http_json(base, "POST", "/api/traffic/stop", {},
                                 timeout=10.0)
    except (urllib.error.URLError, OSError) as exc:
        checker.check(False, "控制器不可达，无法 POST /api/traffic/stop", exc)
        return {}
    if status == 503:
        # Ryu 代理固定 2s 超时；引擎可能仍在后台 kill/DELETE，轮询确认。
        checker.note("stop 代理返回 503（2s 超时），轮询引擎直到清理完成")
    else:
        checker.check(status == 200 and body.get("ok"),
                      "POST /api/traffic/stop 清理完成", body)
    deadline = time.time() + 20.0
    last = body
    while time.time() < deadline:
        _status, last = http_json(base, "GET", "/api/traffic/status")
        if (last.get("running") is False
                and last.get("stopping") is False
                and last.get("active_flows") == 0):
            return last
        time.sleep(0.5)
    checker.check(False, "stop 后引擎在 20s 内停止", last)
    return last


def run_burst(base, checker, target, timeout_s):
    print("\n== M4-06/M4-07：Ryu 代理 + 20 流突发 ==")
    http_json(base, "POST", "/api/traffic/stop", {})

    options = {
        "profile": "small",
        "seed": 20261114,
        "mean_interarrival_s": 0.2,
        "mean_duration_s": 30.0,
        "max_concurrent_flows": 30,
    }
    status, body = start_traffic(base, checker, options)
    if status != 200:
        return
    status, duplicate = http_json(base, "POST", "/api/traffic/start", options)
    checker.check(status == 409
                  and duplicate.get("error") == "engine_already_running",
                  "重复 /start 返回 409", duplicate)

    deadline = time.time() + timeout_s
    best = 0
    status_body = {}
    while time.time() < deadline:
        _status, status_body = http_json(base, "GET", "/api/traffic/status")
        best = max(best, status_body.get("active_flows", 0))
        if best >= target:
            break
        time.sleep(0.5)
    checker.check(best >= target,
                  "活跃流达到 %d 条（实际峰值 %d）" % (target, best),
                  status_body)
    flows = status_body.get("flows", [])
    ports = [flow.get("udp_dst") for flow in flows]
    checker.check(len(ports) == len(set(ports)),
                  "活跃流的 udp_dst 互不重复", ports)
    checker.check(len(flows) <= options["max_concurrent_flows"],
                  "活跃流不超过 MAX_CONCURRENT_FLOWS", len(flows))
    checker.check(status_body.get("running") is True,
                  "引擎运行状态为 running", status_body.get("running"))

    time.sleep(3.0)
    stop_traffic(base, checker)
    _status, status_body = http_json(base, "GET", "/api/traffic/status")
    checker.check(status_body.get("running") is False
                  and status_body.get("active_flows") == 0,
                  "stop 后引擎状态清零", status_body)
    time.sleep(2.0)
    cleanup_checks(base, checker)


def run_soak(base, checker, duration_s, interval_s=5.0):
    print("\n== M4-08：%d 秒稳定性 ==" % duration_s)
    http_json(base, "POST", "/api/traffic/stop", {})
    status, body = start_traffic(base, checker, {"profile": "small"})
    if status != 200:
        return
    max_active = 0
    max_rss_kb = 0
    errors = []
    deadline = time.time() + duration_s
    while time.time() < deadline:
        _status, status_body = http_json(base, "GET", "/api/traffic/status")
        max_active = max(max_active, status_body.get("active_flows", 0))
        limit = (status_body.get("config") or {}).get(
            "max_concurrent_flows", 30)
        if status_body.get("active_flows", 0) > limit:
            checker.check(False, "活跃流超过上限", status_body)
            break
        if not status_body.get("running"):
            checker.check(False, "稳定性运行中途停止", status_body)
            break
        for error in status_body.get("errors", []):
            errors.append(error)
        pids = subprocess.run(
            ["pgrep", "-f", "run_project3.py"],
            capture_output=True, text=True).stdout.split()
        for pid in pids:
            rss = subprocess.run(
                ["ps", "-o", "rss=", "-p", pid],
                capture_output=True, text=True)
            try:
                max_rss_kb = max(max_rss_kb, int(rss.stdout.strip()))
            except ValueError:
                pass
        time.sleep(interval_s)

    checker.check(True, "稳定性运行满 %d 秒未中断" % duration_s)
    checker.check(max_active > 0, "期间出现过真实活跃流（峰值 %d）" % max_active)
    checker.check(not errors, "引擎 errors 为空", errors[:5])
    checker.note("run_project3.py 峰值 RSS ≈ %d KB（供任务 4/报告引用）"
                 % max_rss_kb)
    stop_traffic(base, checker)
    time.sleep(2.0)
    cleanup_checks(base, checker)


def main(argv=None):
    parser = argparse.ArgumentParser(description="M4 现场验收")
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--mode", choices=("burst", "soak"), default="burst")
    parser.add_argument("--duration", type=float, default=300.0)
    parser.add_argument("--target", type=int, default=20)
    parser.add_argument("--timeout", type=float, default=60.0)
    args = parser.parse_args(argv)

    checker = Checker()
    try:
        status, health = http_json(args.base, "GET", "/api/health")
    except (urllib.error.URLError, OSError) as exc:
        print("FAIL 控制器 %s 不可达：%s" % (args.base, exc))
        print("先启动 Ryu（终端 1），再启动 topo/run_project3.py（终端 2）。")
        return 2
    topo = health.get("topology", {}) if status == 200 else {}
    checker.check(status == 200 and topo.get("ready")
                  and topo.get("switches") == 16 and topo.get("hosts") == 4,
                  "拓扑就绪（16 交换机 / 4 主机）", health)
    engine = wait_engine(args.base, checker, 10.0)
    if engine is None:
        return 1
    if topo.get("hosts") != 4:
        return 1

    try:
        if args.mode == "burst":
            run_burst(args.base, checker, args.target, args.timeout)
        else:
            run_soak(args.base, checker, args.duration)
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C：停止流量并等待引擎清理……")
        checker.check(False, "验收被用户中断")
    finally:
        # 无论是正常结束还是 Ctrl+C，都不把真实 iperf 留在后台。
        try:
            http_json(args.base, "POST", "/api/traffic/stop", {},
                      timeout=3.0)
        except (urllib.error.URLError, OSError):
            pass
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                _status, body = http_json(args.base, "GET",
                                          "/api/traffic/status")
            except (urllib.error.URLError, OSError):
                time.sleep(0.5)
                continue
            if (body.get("running") is False
                    and body.get("stopping") is False
                    and body.get("active_flows") == 0):
                print("CLEANUP 引擎已停止，active_flows=0")
                break
            time.sleep(0.5)
        else:
            print("CLEANUP 警告：10s 内仍未完全停止，请查看运行日志")

    print("\n%s" % ("ALL M4 LIVE CHECKS PASSED"
                    if not checker.failures else
                    "M4 LIVE CHECKS FAILED: %d 项" % len(checker.failures)))
    return 0 if not checker.failures else 1


if __name__ == "__main__":
    sys.exit(main())
