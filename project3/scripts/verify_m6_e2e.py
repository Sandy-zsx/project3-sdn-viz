#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M6 端到端联调验收：基线连通、单流、在线切换、停止清理。

前置：

1. ``scripts/start_controller.sh``（终端 1）
2. ``scripts/start_topology.sh``（终端 2，等待“Mininet 就绪”）

脚本只通过 Ryu REST 驱动真实 Mininet/iperf，不 Mock。日志断言读取
``results/logs/controller_*.log`` 与 ``topology_*.log``（由启动脚本生成）；
如果找不到日志，会在输出里明确 NOTE，而不是假装通过。
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_DIR = os.path.join(PROJECT_ROOT, "results", "logs")
REPORT_PATH = os.path.join(PROJECT_ROOT, "results", "verify_live_m6.json")
SINGLE_ID = "m6single"
SPF_ID = "m6spf"
MST_ID = "m6mst"
CUSTOM_ID = "m6custom"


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
        self.results = []

    def check(self, condition, message, detail=""):
        passed = bool(condition)
        print(("PASS " if passed else "FAIL ") + message
              + ("" if passed or detail == "" else "：" + str(detail)))
        self.results.append({"name": message, "passed": passed,
                             "detail": "" if passed else str(detail)})
        return passed

    def note(self, message):
        print("NOTE " + message)
        self.results.append({"name": message, "passed": True,
                             "detail": "note"})

    @property
    def failures(self):
        return [item for item in self.results if not item["passed"]]


def latest_log(prefix):
    files = sorted(glob.glob(os.path.join(LOG_DIR, prefix + "_*.log")))
    return files[-1] if files else None


def read_text(path):
    if not path:
        return ""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


def runtime_log_text():
    """优先读 run_project3.py 自己写的固定日志，再拼上最新 topology 日志。

    引擎/路由日志写在 HTTP 线程里；如果用户开了两个 run_project3，
    终端 tee 可能落在另一个进程，固定文件日志才是可靠来源。
    """
    parts = []
    for path in (
            os.path.join(LOG_DIR, "run_project3.log"),
            latest_log("topology"),
            latest_log("controller"),
    ):
        text = read_text(path)
        if text:
            parts.append(text)
    return "\n".join(parts)


def flow_entries(body, dpid):
    data = body.get(str(dpid), body.get(dpid, []))
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        flows = data.get("flows", [])
        return flows if isinstance(flows, list) else []
    return []


def data_rules_for_switch(base, dpid):
    status, body = http_json(base, "GET", "/stats/flow/%d" % dpid)
    if status != 200:
        return []
    return [flow for flow in flow_entries(body, dpid)
            if flow.get("priority") == 200]


def all_data_rules(base):
    total = 0
    for dpid in range(1, 17):
        total += len(data_rules_for_switch(base, dpid))
    return total


def wait_no_data_rules(base, timeout=12.0):
    """引擎先摘除活跃记录、再 DELETE 流表；等流表真正清空。"""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = all_data_rules(base)
        if last == 0:
            return 0
        time.sleep(0.5)
    return last


def flow_status(base, flow_id):
    _status, body = http_json(base, "GET", "/api/traffic/status")
    for flow in body.get("flows", []):
        if flow.get("flow_id") == flow_id:
            return flow
    return None


def wait_flow(base, flow_id, timeout, present=True):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        flow = flow_status(base, flow_id)
        last = flow
        if (flow is not None) == present:
            return flow
        time.sleep(0.5)
    return last


def wait_engine_idle(base, timeout=20.0):
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        _status, last = http_json(base, "GET", "/api/traffic/status")
        if (last.get("running") is False
                and last.get("stopping") is False
                and last.get("active_flows") == 0):
            return last
        time.sleep(0.5)
    return last


def stop_engine(base):
    try:
        http_json(base, "POST", "/api/traffic/stop", {}, timeout=10.0)
    except (urllib.error.URLError, OSError):
        pass
    return wait_engine_idle(base, timeout=25.0)


def start_trace(base, flows, seed=20261118):
    return http_json(base, "POST", "/api/traffic/start", {
        "profile": "small",
        "seed": seed,
        "trace": {"flows": flows},
    })


def sample_current(base):
    status, body = http_json(base, "GET", "/api/metrics/current")
    return float(body.get("max_utilization", 0.0)) if status == 200 else 0.0


def baseline_checks(base, c):
    print("\n== M6-02：基线连通 ==")
    try:
        status, health = http_json(base, "GET", "/api/health")
    except (urllib.error.URLError, OSError) as exc:
        c.check(False, "控制器 8080 可达", exc)
        return False
    topo = health.get("topology", {}) if status == 200 else {}
    c.check(status == 200 and topo.get("ready")
            and topo.get("switches") == 16
            and topo.get("switch_links") == 24
            and topo.get("hosts") == 4,
            "拓扑 16 交换机 / 24 链路 / 4 主机且 ready", topo)

    status, snapshot = http_json(base, "GET", "/api/topology")
    links = snapshot.get("links", []) if status == 200 else []
    hosts = snapshot.get("hosts", []) if status == 200 else []
    switch_links = [l for l in links if l.get("type") == "switch"]
    host_links = [l for l in links if l.get("type") == "host"]
    c.check(status == 200 and len(switch_links) == 24
            and len(host_links) == 4,
            "拓扑快照 24 交换机链路 + 4 主机链路",
            {"switch": len(switch_links), "host": len(host_links)})
    missing = [host.get("id") for host in hosts
               if not host.get("mac") or not host.get("ip")
               or host.get("port") is None]
    c.check(len(hosts) == 4 and not missing,
            "4 台主机都有 MAC/IP/端口", missing)

    status, algo = http_json(base, "GET", "/api/algo/status")
    c.check(status == 200 and algo.get("default_flows_installed") == 64,
            "默认目的流 64 条", algo.get("default_flows_installed"))

    topo_log = runtime_log_text()
    if topo_log:
        loss_match = re.search(r"pingall 完成：丢包 ([\d.]+)%", topo_log)
        if loss_match:
            loss = float(loss_match.group(1))
            c.check(loss <= 25.0,
                    "pingall 丢包 %.1f%%（允许 ARP 首包丢失）" % loss, loss)
        else:
            c.note("topology 日志中没有 pingall 丢包行")
        ping_match = re.search(
            r"(\d+) packets transmitted, (\d+) received", topo_log)
        if ping_match:
            sent, received = int(ping_match.group(1)), int(ping_match.group(2))
            c.check(sent == 4 and received == 4,
                    "h1->h4 ping 4/4", {"sent": sent, "received": received})
        else:
            c.note("topology 日志中没有 h1->h4 ping 结果")
    else:
        c.note("未找到 topology_*.log；请用 scripts/start_topology.sh 启动，"
               "再目视终端确认 pingall/h1->h4 ping")
    return True


def single_flow_checks(base, c):
    print("\n== M6-03：单流端到端 ==")
    stop_engine(base)
    status, body = start_trace(base, [{
        "id": SINGLE_ID, "t": 0, "src": "h1", "dst": "h4",
        "rate_mbps": 5.0, "duration_s": 10.0,
    }])
    c.check(status == 200 and body.get("ok"), "启动单流 h1->h4 5Mbps/10s", body)
    if status != 200:
        return
    flow = wait_flow(base, SINGLE_ID, 10.0)
    c.check(flow is not None, "引擎报告单流已建立", flow)
    if flow is None:
        return
    path = flow.get("switch_path") or []
    c.check(flow.get("strategy") == "spf", "单流使用 SPF", flow.get("strategy"))
    c.check(len(path) > 0, "路径含交换机", path)

    counts = {name: len(data_rules_for_switch(base, int(name[1:])))
              for name in path}
    c.check(all(count == 1 for count in counts.values()),
            "路径上每台交换机 1 条 priority-200 规则", counts)
    udp_dst = flow.get("udp_dst")
    if path:
        rules = data_rules_for_switch(base, int(path[0][1:]))
        if rules:
            match = rules[0].get("match", {})
            observed = match.get("tp_dst", match.get("udp_dst"))
            c.check(observed == udp_dst,
                    "流表 match 端口与 udp_dst 一致",
                    {"match": match, "expected": udp_dst})

    peak = 0.0
    for _ in range(10):
        peak = max(peak, sample_current(base))
        time.sleep(1.0)
    c.check(peak >= 5.0, "单流期间 utilization 上升（峰值 %.1f%%）" % peak, peak)

    finished = wait_flow(base, SINGLE_ID, 12.0, present=False)
    c.check(finished is None, "10s 后单流结束", finished)
    residual = wait_no_data_rules(base)
    c.check(residual == 0, "单流结束后 16 台交换机无 priority-200 残留",
            residual)

    time.sleep(2.0)
    final = 0.0
    for _ in range(8):
        final = sample_current(base)
        time.sleep(1.0)
    c.check(final <= max(3.0, peak * 0.20),
            "停流后利用率回落（final %.1f%%）" % final, final)

    topo_log = runtime_log_text()
    if topo_log:
        c.check(re.search(
            r"\[Traffic\] Flow h1->h4 \(5(?:\.0)?Mbps\) "
            r"routed via \[SPF\]", topo_log) is not None,
            "日志出现要求的 SPF 路由行")
    else:
        c.note("未找到 topology 日志，SPF 路由行请目视终端 2")


def strategy_checks(base, c):
    print("\n== M6-04：在线策略切换 ==")
    stop_engine(base)
    status, body = start_trace(base, [
        {"id": SPF_ID, "t": 0, "src": "h1", "dst": "h4",
         "rate_mbps": 5.0, "duration_s": 35.0},
        {"id": MST_ID, "t": 10, "src": "h2", "dst": "h3",
         "rate_mbps": 4.0, "duration_s": 10.0},
        {"id": CUSTOM_ID, "t": 20, "src": "h3", "dst": "h2",
         "rate_mbps": 4.0, "duration_s": 10.0},
    ])
    c.check(status == 200 and body.get("ok"),
            "启动三流 trace（SPF/MST/CUSTOM）", body)
    if status != 200:
        return
    flow_a = wait_flow(base, SPF_ID, 10.0)
    c.check(flow_a is not None, "SPF 流已建立", flow_a)
    if flow_a is None:
        return
    path_a = list(flow_a.get("switch_path") or [])
    cookie_a = flow_a.get("cookie")

    status, switched = http_json(base, "POST", "/api/algo/switch",
                                 {"strategy": "mst"})
    c.check(status == 200 and switched.get("strategy") == "mst"
            and switched.get("previous") == "spf"
            and switched.get("existing_flows_unchanged") is True,
            "切换到 MST，previous=spf、已建流不变", switched)
    flow_a_after = flow_status(base, SPF_ID)
    c.check(flow_a_after is not None
            and flow_a_after.get("strategy") == "spf"
            and flow_a_after.get("cookie") == cookie_a
            and list(flow_a_after.get("switch_path") or []) == path_a,
            "切换后 SPF 已建流 cookie/路径/策略未变",
            flow_a_after)

    flow_b = wait_flow(base, MST_ID, 18.0)
    c.check(flow_b is not None and flow_b.get("strategy") == "mst",
            "第 10s 的新流使用 MST", flow_b)

    status, switched = http_json(base, "POST", "/api/algo/switch",
                                 {"strategy": "custom"})
    c.check(status == 200 and switched.get("strategy") == "custom"
            and switched.get("previous") == "mst",
            "切换到 CUSTOM，previous=mst", switched)
    flow_c = wait_flow(base, CUSTOM_ID, 25.0)
    c.check(flow_c is not None and flow_c.get("strategy") == "custom",
            "第 20s 的新流使用 CUSTOM", flow_c)
    flow_a_late = flow_status(base, SPF_ID)
    c.check(flow_a_late is not None
            and flow_a_late.get("strategy") == "spf"
            and flow_a_late.get("cookie") == cookie_a
            and list(flow_a_late.get("switch_path") or []) == path_a,
            "CUSTOM 切换后最早的 SPF 流仍保持原 cookie/路径", flow_a_late)

    topo_log = runtime_log_text()
    if topo_log:
        c.check("[MST]" in topo_log and "[CUSTOM]" in topo_log,
                "日志出现 [MST] 与 [CUSTOM] 路由行")
    else:
        c.note("未找到 topology 日志，MST/CUSTOM 路由行请目视终端 2")

    http_json(base, "POST", "/api/algo/switch", {"strategy": "spf"})
    stop_engine(base)


def cleanup_checks(base, c):
    print("\n== M6-05：停止清理 ==")
    stop_engine(base)
    status, algo = http_json(base, "GET", "/api/algo/status")
    c.check(status == 200 and algo.get("active_flows") == 0,
            "控制器 active_flows=0", algo)
    c.check(algo.get("default_flows_installed") == 64,
            "默认目的流 64 条保留", algo.get("default_flows_installed"))
    residual = wait_no_data_rules(base)
    c.check(residual == 0, "16 台交换机无 priority-200 残留", residual)

    status, current = http_json(base, "GET", "/api/metrics/current")
    c.check(status == 200 and current.get("reserved_mbps_total") == 0,
            "reserved_mbps_total=0", current.get("reserved_mbps_total"))

    final = 0.0
    for _ in range(15):
        final = sample_current(base)
        if final < 3.0:
            break
        time.sleep(1.0)
    c.check(final < 3.0, "停止后利用率回落到 <3%%（当前 %.2f%%）" % final,
            final)

    pgrep = subprocess.run(["pgrep", "-c", "iperf"],
                           capture_output=True, text=True)
    count = int(pgrep.stdout.strip() or 0)
    c.check(count == 0, "无 iperf 进程残留", count)
    zombies = subprocess.run(
        ["ps", "-eo", "stat=,comm="], capture_output=True, text=True)
    zombie_iperf = [line for line in zombies.stdout.splitlines()
                    if line.strip().endswith(" iperf")
                    and line.strip().startswith("Z")]
    c.check(not zombie_iperf, "无僵尸 iperf", zombie_iperf)


def main(argv=None):
    parser = argparse.ArgumentParser(description="M6 端到端验收")
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--report", default=REPORT_PATH)
    args = parser.parse_args(argv)

    c = Checker()
    if not baseline_checks(args.base, c):
        return 1
    try:
        single_flow_checks(args.base, c)
        strategy_checks(args.base, c)
        cleanup_checks(args.base, c)
    finally:
        stop_engine(args.base)

    report = {
        "ok": not c.failures,
        "time": datetime.now().isoformat(timespec="seconds"),
        "base": args.base,
        "checks": c.results,
        "controller_log": latest_log("controller"),
        "topology_log": latest_log("topology"),
        "run_log": os.path.join(LOG_DIR, "run_project3.log"),
    }
    try:
        with open(args.report, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
        print("REPORT %s" % args.report)
    except OSError as exc:
        print("WARN 报告写入失败：%s" % exc)

    print("\n%s" % ("ALL M6 LIVE CHECKS PASSED"
                    if not c.failures else
                    "M6 LIVE CHECKS FAILED: %d 项" % len(c.failures)))
    return 0 if not c.failures else 1


if __name__ == "__main__":
    sys.exit(main())
