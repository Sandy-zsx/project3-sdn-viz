#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M7 对比实验：同一 trace 回放 SPF / MST / Custom。

实验在**独立进程**里跑，只通过 Ryu REST 操作真实 Mininet/iperf；不进入
Ryu 事件循环。每一轮：

1. stop 引擎，清空上一轮流表，等利用率回落到 <2%；
2. 切换策略；
3. ``POST /api/traffic/start {"trace": ...}`` 回放同一份 trace；
4. 每秒采样 ``/api/metrics/current`` 与 ``/api/traffic/status``；
5. trace 结束后再等 ``--tail`` 秒观察回落，stop 并检查清理。

产物（``--outdir``，默认 ``results/``）::

    compare_<profile>_<seed>_<strategy>.csv
    compare_<profile>_<seed>_summary.json
    compare_<profile>_<seed>.md
    compare_<profile>_<seed>.svg

用法::

    python3 benchmarks/experiment_compare.py --gen-trace --seed 20261114
    python3 benchmarks/experiment_compare.py --dry-run
    python3 benchmarks/experiment_compare.py --repeat 2
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config  # noqa: E402
from benchmarks import trace_gen  # noqa: E402

STRATEGY_COLORS = {"spf": "#2563eb", "mst": "#dc2626", "custom": "#16a34a"}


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


def wait_engine_idle(base, timeout=25.0):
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
    return wait_engine_idle(base)


IPERF_REPORT_RE = re.compile(
    r"([\d.]+)\s+Mbits/sec\s+[\d.]+\s*ms\s+(\d+)/(\d+)\s+\(([\d.]+)%\)")

# 活跃链路阈值：单条链路整场峰值严格大于 0.05% 才计入 active_links。
ACTIVE_LINK_PEAK_THRESHOLD_PCT = 0.05


def aggregate_link_peak_metrics(samples):
    """按逐链路 samples 计算 peak/mean_active_link_peak。

    ``peak_max_util``：所有采样、所有链路的最大值；
    ``peak_l``：每条链路整场最大值；
    ``active_links``：peak_l > 0.05% 的链路数；
    ``mean_active_link_peak_util``：活跃链路 peak_l 的平均值。
    没有活跃链路时返回 0.0 / 0，不做除零。
    """
    peaks = {}
    for sample in samples or []:
        links = sample.get("links") or {}
        for link_id, value in links.items():
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            peaks[link_id] = max(peaks.get(link_id, 0.0), number)
    active = [value for value in peaks.values()
              if value > ACTIVE_LINK_PEAK_THRESHOLD_PCT]
    return {
        "peak_max_util": max(peaks.values()) if peaks else 0.0,
        "mean_active_link_peak_util": (
            sum(active) / len(active) if active else 0.0),
        "active_links": len(active),
    }


def iperf_log_path(flow_id, role):
    return os.path.join(config.LOGS_DIR,
                        "flow_%s_%s.log" % (flow_id, role))


def capture_log_offsets(trace_ids):
    offsets = {}
    for flow_id in trace_ids:
        offsets[flow_id] = {}
        for role in ("client", "server"):
            try:
                offsets[flow_id][role] = os.path.getsize(
                    iperf_log_path(flow_id, role))
            except OSError:
                offsets[flow_id][role] = 0
    return offsets


def parse_iperf_logs(trace_ids, offsets):
    """从本轮新增的 iperf 日志解析吞吐与丢包（client 优先，server 兜底）。"""
    bandwidth = 0.0
    lost = 0
    total = 0
    reports = 0
    missing = 0
    for flow_id in trace_ids:
        matches = []
        for role in ("client", "server"):
            path = iperf_log_path(flow_id, role)
            try:
                with open(path, "rb") as handle:
                    handle.seek(offsets.get(flow_id, {}).get(role, 0))
                    text = handle.read().decode("utf-8", "replace")
            except OSError:
                continue
            matches = IPERF_REPORT_RE.findall(text)
            if matches:
                break
        if not matches:
            missing += 1
            continue
        rate, lost_one, total_one, _pct = matches[-1]
        bandwidth += float(rate)
        lost += int(lost_one)
        total += int(total_one)
        reports += 1
    loss_pct = (lost / total * 100.0) if total else None
    return {
        "client_reports": reports,
        "missing_reports": missing,
        "throughput_mbps_total": round(bandwidth, 3),
        "lost_datagrams": lost,
        "total_datagrams": total,
        "loss_pct": (None if loss_pct is None else round(loss_pct, 4)),
    }


def current_util(base):
    status, body = http_json(base, "GET", "/api/metrics/current")
    return float(body.get("max_utilization", 0.0)) if status == 200 else 0.0


def wait_util_below(base, threshold, timeout=30.0):
    deadline = time.time() + timeout
    value = current_util(base)
    while time.time() < deadline and value >= threshold:
        time.sleep(1.0)
        value = current_util(base)
    return value


def p95(values):
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, int(math.ceil(0.95 * len(ordered))) - 1)
    return ordered[index]


def p50(values):
    return p95(values) if len(values) <= 1 else sorted(values)[
        max(0, int(math.ceil(0.50 * len(values))) - 1)]


def ensure_trace(args):
    if args.trace:
        path = args.trace if os.path.isabs(args.trace) else os.path.join(
            PROJECT_ROOT, args.trace)
        trace = trace_gen.load_trace(path)
        return path, trace
    path = os.path.join(config.TRACES_DIR, "trace_%d.json" % args.seed)
    trace = trace_gen.generate_trace(args.seed, args.profile, args.flows)
    trace_gen.write_trace(trace, path)
    return path, trace


def run_strategy(args, base, trace_path, trace, strategy, round_no):
    """跑一轮；返回 samples、flows、summary。"""
    stop_engine(base)
    reset_value = wait_util_below(base, 2.0, timeout=args.reset_timeout)

    status, switched = http_json(base, "POST", "/api/algo/switch",
                                 {"strategy": strategy})
    if status != 200 or switched.get("strategy") != strategy:
        raise RuntimeError("切换策略 %s 失败：%s" % (strategy, switched))

    trace_ids = [flow["id"] for flow in trace.get("flows", [])
                 if flow.get("id")]
    offsets = capture_log_offsets(trace_ids)
    start_options = {
        "profile": trace.get("profile", args.profile),
        "seed": int(trace.get("seed", args.seed)),
        "trace": trace_path,
    }
    if args.startup_grace is not None:
        start_options["startup_grace_s"] = args.startup_grace
    status, started = http_json(base, "POST", "/api/traffic/start",
                                start_options, timeout=10.0)
    if status != 200 or not started.get("ok"):
        raise RuntimeError("启动 trace 失败：%s" % started)

    duration = trace_gen.trace_duration(trace)
    deadline = time.time() + duration + args.tail
    rows = []
    flows = {}
    errors = []
    skipped = 0
    topology_state = {"nodes": [], "links": []}
    started_wall = datetime.now().isoformat(timespec="seconds")
    while time.time() < deadline:
        status, current = http_json(base, "GET", "/api/metrics/current")
        _st, engine_status = http_json(base, "GET", "/api/traffic/status")
        if status != 200 or not engine_status.get("running"):
            errors.append("引擎在实验中途停止")
            break
        skipped = max(skipped, int(engine_status.get("skipped", 0)))
        row = {
            "strategy": strategy,
            "ts": round(float(current.get("ts", time.time())), 3),
            "max_util": float(current.get("max_utilization", 0.0)),
            "avg_util": float(current.get("avg_utilization", 0.0)),
            "active_flows": int(engine_status.get("active_flows", 0)),
        }
        if args.capture_links:
            _ts, snapshot = http_json(base, "GET", "/api/topology")
            if _ts == 200:
                links = snapshot.get("links", [])
                topology_state = {
                    "nodes": [{
                        "id": node.get("id"),
                        "name": node.get("name"),
                        "type": node.get("type"),
                    } for node in snapshot.get("nodes", [])] + [{
                        "id": host.get("id"),
                        "name": host.get("id"),
                        "type": "host",
                    } for host in snapshot.get("hosts", [])],
                    "links": [{
                        "id": link.get("id"),
                        "src": link.get("src"),
                        "dst": link.get("dst"),
                        "type": link.get("type"),
                        "capacity_mbps": link.get("capacity_mbps"),
                    } for link in links],
                }
                row["links"] = {
                    link.get("id"): round(float(link.get("utilization", 0.0)), 3)
                    for link in links if link.get("id")
                }
        rows.append(row)
        for flow in engine_status.get("flows", []):
            flow_id = flow.get("flow_id")
            if flow_id and flow_id not in flows:
                flows[flow_id] = {
                    "flow_id": flow_id,
                    "strategy": flow.get("strategy"),
                    "hops": flow.get("hops"),
                    "compute_ms": flow.get("compute_ms"),
                    "overcommit": bool(flow.get("overcommit")),
                    "switch_hops": len(flow.get("switch_path") or []),
                }
        for error in engine_status.get("errors", []):
            errors.append(error)
        time.sleep(1.0)

    stopped = stop_engine(base)
    final_util = wait_util_below(base, 2.0, timeout=args.reset_timeout)
    ended_wall = datetime.now().isoformat(timespec="seconds")

    max_values = [row["max_util"] for row in rows]
    avg_values = [row["avg_util"] for row in rows]
    compute = [flow["compute_ms"] for flow in flows.values()
               if flow["compute_ms"] is not None]
    hops = [flow["hops"] for flow in flows.values()
            if flow["hops"] is not None]
    switch_hops = [flow["switch_hops"] for flow in flows.values()]
    summary = {
        "strategy": strategy,
        "round": round_no,
        "started_at": started_wall,
        "ended_at": ended_wall,
        "trace_hash": trace_gen.trace_hash(trace),
        "reset_util_before": reset_value,
        "final_util": final_util,
        "samples": len(rows),
        "peak_max_util": max(max_values) if max_values else 0.0,
        "p95_max_util": p95(max_values),
        "mean_max_util": (sum(max_values) / len(max_values)
                          if max_values else 0.0),
        "mean_avg_util": (sum(avg_values) / len(avg_values)
                          if avg_values else 0.0),
        "flows_seen": len(flows),
        "mean_hops": (sum(hops) / len(hops) if hops else 0.0),
        "mean_switch_hops": (sum(switch_hops) / len(switch_hops)
                             if switch_hops else 0.0),
        "overcommit_flows": sum(1 for flow in flows.values()
                                if flow["overcommit"]),
        "compute_p50_ms": p50(compute),
        "compute_p95_ms": p95(compute),
        "compute_mean_ms": (sum(compute) / len(compute) if compute else 0.0),
        "skipped": skipped,
        "errors": errors,
        "iperf": parse_iperf_logs(trace_ids, offsets),
        "ok": bool(rows) and not errors,
    }
    return rows, flows, summary, topology_state


def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["strategy", "ts", "max_util",
                                "avg_util", "active_flows"],
            extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def build_summary(trace_path, trace, rounds, tag=""):
    strategies = sorted({item["strategy"] for item in rounds})
    summary = {"spf": {}, "mst": {}, "custom": {}}
    first_round = {}
    for item in rounds:
        if item["round"] == 1:
            first_round[item["strategy"]] = item
    baseline = first_round.get("spf", {})
    for strategy in strategies:
        item = first_round.get(strategy, {})
        base_peak = baseline.get("peak_max_util", 0.0)
        peak = item.get("peak_max_util", 0.0)
        summary[strategy] = {
            "peak_max_util": peak,
            "p95_max_util": item.get("p95_max_util", 0.0),
            "mean_max_util": item.get("mean_max_util", 0.0),
            "mean_avg_util": item.get("mean_avg_util", 0.0),
            "mean_hops": item.get("mean_hops", 0.0),
            "mean_switch_hops": item.get("mean_switch_hops", 0.0),
            "overcommit_flows": item.get("overcommit_flows", 0),
            "flows_seen": item.get("flows_seen", 0),
            "compute_p50_ms": item.get("compute_p50_ms", 0.0),
            "compute_p95_ms": item.get("compute_p95_ms", 0.0),
            "iperf_throughput_mbps": item.get("iperf", {}).get(
                "throughput_mbps_total", 0.0),
            "iperf_loss_pct": item.get("iperf", {}).get("loss_pct"),
            "iperf_reports": item.get("iperf", {}).get("client_reports", 0),
            "peak_change_vs_spf_pct": (
                (peak - base_peak) / base_peak * 100.0
                if base_peak > 0 else 0.0),
        }

    repeatability = {}
    for strategy in strategies:
        peaks = [item["peak_max_util"] for item in rounds
                 if item["strategy"] == strategy]
        if len(peaks) > 1:
            base = peaks[0] or 1.0
            repeatability[strategy] = {
                "peaks": peaks,
                "max_diff_pct": max(abs(p - peaks[0]) / base * 100.0
                                    for p in peaks),
            }
    return {
        "ok": all(item.get("ok", False) for item in rounds),
        "profile": trace.get("profile"),
        "seed": trace.get("seed"),
        "trace": trace_path,
        "trace_hash": trace_gen.trace_hash(trace),
        "tag": tag,
        "trace_duration_s": trace_gen.trace_duration(trace),
        "flow_count": len(trace.get("flows", [])),
        "strategies": strategies,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "rounds": rounds,
        "comparison": summary,
        "repeatability": repeatability,
    }


def write_svg(path, rounds):
    first = [item for item in rounds if item["round"] == 1]
    width, height = 960, 420
    left, top, right, bottom = 70, 40, 30, 55
    plot_w = width - left - right
    plot_h = height - top - bottom
    all_rows = [row for item in first for row in item.get("rows", [])]
    if not all_rows:
        return
    common_zero = min(row["ts"] for row in all_rows)
    series = {}
    for item in first:
        strategy = item["strategy"]
        rows = item.get("rows", [])
        if not rows:
            continue
        series[strategy] = [
            (row["ts"] - common_zero, row["max_util"]) for row in rows]
    max_time = max(series[strategy][-1][0] for strategy in series)
    max_time = max(1.0, max_time)
    max_util = max([1.0] + [value for points in series.values()
                            for _, value in points])
    y_max = max(100.0, math.ceil(max_util / 10.0) * 10.0)

    def x(value):
        return left + value / max_time * plot_w

    def y(value):
        return top + plot_h - value / y_max * plot_h

    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d">'
        % (width, height),
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<text x="%d" y="24" font-size="16" font-family="sans-serif">'
        'Max link utilization over time</text>' % left,
    ]
    for tick in range(0, int(y_max) + 1, max(10, int(y_max // 5))):
        yy = y(tick)
        parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" '
                     'stroke="#e5e7eb"/>' % (left, yy, left + plot_w, yy))
        parts.append('<text x="%d" y="%.1f" font-size="11" '
                     'text-anchor="end" font-family="sans-serif">%d%%</text>'
                     % (left - 8, yy + 4, tick))
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#111827"/>'
                 % (left, top + plot_h, left + plot_w, top + plot_h))
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#111827"/>'
                 % (left, top, left, top + plot_h))
    legend_x = left + plot_w - 180
    for index, strategy in enumerate(sorted(series)):
        points = series[strategy]
        if not points:
            continue
        color = STRATEGY_COLORS.get(strategy, "#111827")
        coords = " ".join("%.1f,%.1f" % (x(t), y(v)) for t, v in points)
        parts.append('<polyline fill="none" stroke="%s" stroke-width="2" '
                     'points="%s"/>' % (color, coords))
        legend_y = top + 16 + index * 18
        parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" '
                     'stroke-width="3"/>'
                     % (legend_x, legend_y, legend_x + 24, legend_y, color))
        parts.append('<text x="%d" y="%d" font-size="12" '
                     'font-family="sans-serif">%s</text>'
                     % (legend_x + 30, legend_y + 4, strategy.upper()))
    parts.append('</svg>')
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(parts))


def write_markdown(path, summary):
    lines = [
        "# M7 对比实验：%s / seed %s" % (summary["profile"], summary["seed"]),
        "",
        "- trace: `%s`" % summary["trace"],
        "- trace sha256: `%s`" % summary["trace_hash"],
        "- 生成时间: %s" % summary["generated_at"],
        "",
        "| 策略 | 峰值 max util | p95 max util | 均值 max | 均值 avg | "
        "平均跳数 | overcommit 流 | 决策 p95 (ms) | iperf 总吞吐(Mbps) | "
        "丢包率 | 峰值相对 SPF |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for strategy in ("spf", "mst", "custom"):
        item = summary["comparison"].get(strategy)
        if not item:
            continue
        lines.append(
            "| %s | %.2f%% | %.2f%% | %.2f%% | %.2f%% | %.2f | %d | %.3f | %.2f | %s | %+.1f%% |"
            % (strategy.upper(), item["peak_max_util"],
               item["p95_max_util"], item["mean_max_util"],
               item["mean_avg_util"], item["mean_hops"],
               item["overcommit_flows"], item["compute_p95_ms"],
               item.get("iperf_throughput_mbps", 0.0),
               ("-" if item.get("iperf_loss_pct") is None
                else "%.3f%%" % item["iperf_loss_pct"]),
               item["peak_change_vs_spf_pct"]))
    comp = summary["comparison"]
    if "spf" in comp and "custom" in comp:
        spf, custom = comp["spf"], comp["custom"]
        lines.extend([
            "",
            "## 自动摘要（仅引用上表数字）",
            "",
            "- CUSTOM 峰值 %.2f%%，SPF %.2f%%，相对变化 %+.1f%%。"
            % (custom["peak_max_util"], spf["peak_max_util"],
               custom["peak_change_vs_spf_pct"]),
            "- 平均跳数：CUSTOM %.2f，SPF %.2f，MST %.2f。"
            % (custom["mean_hops"], spf["mean_hops"],
               comp.get("mst", {}).get("mean_hops", 0.0)),
            "- 决策 p95：CUSTOM %.3fms，SPF %.3fms，MST %.3fms。"
            % (custom["compute_p95_ms"], spf["compute_p95_ms"],
               comp.get("mst", {}).get("compute_p95_ms", 0.0)),
            "- overcommit 流数：CUSTOM %d，SPF %d，MST %d。"
            % (custom["overcommit_flows"], spf["overcommit_flows"],
               comp.get("mst", {}).get("overcommit_flows", 0)),
        ])
    if summary.get("repeatability"):
        lines.extend(["", "## 可重复性（同 trace 多轮峰值差异）", ""])
        for strategy, item in summary["repeatability"].items():
            lines.append("- %s: peaks=%s, max_diff=%.2f%%"
                         % (strategy.upper(), item["peaks"],
                            item["max_diff_pct"]))
    lines.extend([
        "",
        "> 本文件由 `benchmarks/experiment_compare.py` 根据真实采样生成；",
        "> 未填写的结论需要在报告中结合 CSV/SVG 再分析。",
        "",
    ])
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def atomic_json(path, payload):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def write_scenario(args, trace_path, trace, rounds):
    """把逐链路采样写成一个前端可回放的场景文件 + index。"""
    if not args.scenario_id or not re.fullmatch(
            r"[A-Za-z0-9_.-]+", args.scenario_id):
        raise RuntimeError("--capture-links 需要合法的 --scenario-id")
    first = [item for item in rounds if item["round"] == 1]
    if not first:
        raise RuntimeError("没有第 1 轮数据，无法生成场景")
    topology = first[0].get("topology") or {"nodes": [], "links": []}
    strategies = {}
    for item in first:
        rows = item.get("rows", [])
        if not rows:
            continue
        zero = float(rows[0]["ts"])
        samples = []
        for row in rows:
            sample = {
                "t": round(float(row["ts"]) - zero, 3),
                "max_util": row["max_util"],
                "avg_util": row["avg_util"],
                "active_flows": row["active_flows"],
            }
            if "links" in row:
                sample["links"] = row["links"]
            samples.append(sample)
        summary = {key: value for key, value in item.items()
                   if key not in ("rows", "flows", "topology")}
        if samples and any(sample.get("links") for sample in samples):
            summary.update(aggregate_link_peak_metrics(samples))
        strategies[item["strategy"]] = {
            "summary": summary,
            "samples": samples,
        }
    payload = {
        "ok": True,
        "id": args.scenario_id,
        "name": args.scenario_name or args.scenario_id,
        "topology": args.topology_name,
        "profile": trace.get("profile", args.profile),
        "seed": trace.get("seed", args.seed),
        "trace": trace_path,
        "trace_hash": trace_gen.trace_hash(trace),
        "duration_s": trace_gen.trace_duration(trace),
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "nodes": topology.get("nodes", []),
        "links": topology.get("links", []),
        "strategies": strategies,
    }
    os.makedirs(args.scenario_dir, exist_ok=True)
    atomic_json(os.path.join(args.scenario_dir,
                             args.scenario_id + ".json"), payload)
    index_path = os.path.join(args.scenario_dir, "index.json")
    try:
        with open(index_path, "r", encoding="utf-8") as handle:
            index = json.load(handle)
        entries = {entry["id"]: entry
                   for entry in index.get("scenarios", [])}
    except (OSError, ValueError):
        entries = {}
    entries[args.scenario_id] = {
        "id": args.scenario_id,
        "name": payload["name"],
        "topology": payload["topology"],
        "profile": payload["profile"],
        "trace_hash": payload["trace_hash"],
        "duration_s": payload["duration_s"],
        "captured_at": payload["captured_at"],
        "strategies": sorted(strategies),
        "summary": {key: value.get("summary", {})
                    for key, value in strategies.items()},
    }
    atomic_json(index_path, {
        "ok": True,
        "scenarios": sorted(entries.values(), key=lambda item: item["id"]),
    })
    print("scenario: %s" % os.path.join(
        args.scenario_dir, args.scenario_id + ".json"))


def _main(argv=None):
    parser = argparse.ArgumentParser(description="M7 对比实验")
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--seed", type=int, default=config.SEED)
    parser.add_argument("--profile", default=config.DEFAULT_PROFILE,
                        choices=list(config.PROFILE_NAMES))
    parser.add_argument("--flows", type=int, default=30)
    parser.add_argument("--trace", default=None)
    parser.add_argument("--strategies", default="spf,mst,custom")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--tail", type=float, default=15.0)
    parser.add_argument("--startup-grace", type=float, default=None,
                        help="覆盖引擎 iperf 启动等待；burst 场景用 0.02")
    parser.add_argument("--reset-timeout", type=float, default=30.0)
    parser.add_argument("--tag", default="",
                        help="输出文件名后缀，如 light（避免覆盖重载结果）")
    parser.add_argument("--capture-links", action="store_true",
                        help="每秒抓 /api/topology，生成前端回放场景数据")
    parser.add_argument("--scenario-id", default=None,
                        help="场景 id，如 heavy_4x4 / light_4x4 / dumbbell")
    parser.add_argument("--scenario-name", default=None,
                        help="场景显示名，如 重载 4×4")
    parser.add_argument("--topology-name", default="grid",
                        choices=("grid", "dumbbell"))
    parser.add_argument("--scenario-dir",
                        default=os.path.join(config.RESULTS_DIR, "scenarios"))
    parser.add_argument("--outdir", default=config.RESULTS_DIR)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    strategies = [item.strip().lower()
                  for item in args.strategies.split(",") if item.strip()]
    bad = [item for item in strategies if item not in config.STRATEGIES]
    if bad:
        print("非法策略: %s" % ", ".join(bad), file=sys.stderr)
        return 2
    if args.repeat < 1:
        print("--repeat 必须 >= 1", file=sys.stderr)
        return 2

    trace_path, trace = ensure_trace(args)
    duration = trace_gen.trace_duration(trace)
    digest = trace_gen.trace_hash(trace)
    if args.dry_run:
        print("trace: %s" % trace_path)
        print("trace sha256: %s" % digest)
        print("profile: %s, flows: %d, duration: %.2fs"
              % (trace.get("profile"), len(trace["flows"]), duration))
        for round_no in range(1, args.repeat + 1):
            print("round %d:" % round_no)
            for strategy in strategies:
                print("  stop -> reset -> switch %s -> start trace -> "
                      "sample %.0fs -> stop"
                      % (strategy, duration + args.tail))
        return 0

    try:
        status, health = http_json(args.base, "GET", "/api/health")
    except (urllib.error.URLError, OSError) as exc:
        print("控制器不可达：%s" % exc, file=sys.stderr)
        return 3
    if status != 200 or not health.get("topology", {}).get("ready"):
        print("拓扑未就绪：%s" % health, file=sys.stderr)
        return 3
    status, engine_status = http_json(args.base, "GET",
                                      "/api/traffic/status")
    if status != 200 or not engine_status.get("ok"):
        print("流量引擎离线：%s" % engine_status, file=sys.stderr)
        return 3

    os.makedirs(args.outdir, exist_ok=True)
    prefix = "compare_%s_%d" % (trace.get("profile", args.profile),
                                trace.get("seed", args.seed))
    if args.tag:
        prefix += "_" + args.tag
    rounds = []
    try:
        for round_no in range(1, max(1, args.repeat) + 1):
            for strategy in strategies:
                print("[round %d] %s ..." % (round_no, strategy.upper()))
                rows, flows, item, topology_state = run_strategy(
                    args, args.base, trace_path, trace, strategy, round_no)
                item["rows"] = rows
                item["flows"] = flows
                item["topology"] = topology_state
                rounds.append(item)
                suffix = "" if round_no == 1 else "_r%d" % round_no
                csv_path = os.path.join(
                    args.outdir, "%s_%s%s.csv" % (prefix, strategy, suffix))
                write_csv(csv_path, rows)
                item["csv"] = csv_path
                print("  samples=%d peak=%.2f%% p95=%.2f%% hops=%.2f "
                      "compute_p95=%.3fms"
                      % (item["samples"], item["peak_max_util"],
                         item["p95_max_util"], item["mean_hops"],
                         item["compute_p95_ms"]))
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C，停止流量并保存已完成的轮次……")
        stop_engine(args.base)
    except Exception as exc:                                 # noqa: BLE001
        print("实验失败：%s" % exc, file=sys.stderr)
        stop_engine(args.base)
        return 4
    finally:
        stop_engine(args.base)

    if not rounds:
        print("没有完成任何轮次", file=sys.stderr)
        return 4
    summary_path = os.path.join(args.outdir, "%s_summary.json" % prefix)
    md_path = os.path.join(args.outdir, "%s.md" % prefix)
    svg_path = os.path.join(args.outdir, "%s.svg" % prefix)
    write_svg(svg_path, rounds)
    if args.capture_links:
        try:
            write_scenario(args, trace_path, trace, rounds)
        except RuntimeError as exc:
            print("场景写入失败：%s" % exc, file=sys.stderr)
            return 6
    summary = build_summary(trace_path, trace, rounds, tag=args.tag)
    # 报告里不塞逐秒数据；CSV 已经保存完整序列。
    for item in summary["rounds"]:
        item.pop("rows", None)
        item.pop("flows", None)
    atomic_json(summary_path, summary)
    write_markdown(md_path, summary)
    print("summary: %s" % summary_path)
    print("markdown: %s" % md_path)
    print("svg: %s" % svg_path)
    if not summary.get("ok"):
        print("实验存在失败轮次，见 summary.rounds[].errors", file=sys.stderr)
        return 5
    return 0


if __name__ == "__main__":
    sys.exit(_main())
