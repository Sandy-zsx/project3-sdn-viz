#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T35：funnel 拥堵场景一键录制。

流程（后台线程，不阻塞 Flask）：
  应用 p3_funnel_single_sink → 等待重建完成/ P3 就绪 →
  启动本地 trace funnel_all_to_h4（h1/h2/h3 从 t=0 同时发往 h4，
  合计 18 Mbps，打满 10 Mbps 的 h4 接入链路）→
  0.5s 采样 15s → 自动 stop → 再采 5s 回落 →
  确认 active_flows=0 → 写 limitation/funnel_capture_*.json →
  更新 static/data/p3_showcase/index.json 的 limitation 指针。

只使用 P3 真实 metrics/topology；失败不写文件、不改索引。
"""
import datetime
import json
import os
import re
import threading
import time

import requests

import config
from backend import agent_client, p3_client
from topology_spec import normalize_spec, topology_signature

LIMIT_DIR = config.STATIC_DIR / "data" / "p3_showcase" / "limitation"
INDEX_PATH = config.STATIC_DIR / "data" / "p3_showcase" / "index.json"
FUNNEL_SPEC = "p3_funnel_single_sink.json"
TRACE_PATH = str(config.FUNNEL_TRACE_PATH)
CONGESTION_HOST = "h4"
TRACE_START_WINDOW = 1.0
# h4 接入链路 10 Mbps；低于 1.2 倍无法稳定展示超卖。
MIN_OFFERED_MBPS = 12.0
RECORD_SECONDS = 15.0
TAIL_SECONDS = 5.0
SAMPLE_INTERVAL = 0.5
# P3 端口统计用 EWMA（α=0.5，2s 周期）；流量刚启动时利用率会从 0
# 缓慢爬升。先等到瓶颈真正 >=80%，再开始 15s 录制窗口，避免回放里
# 大部分帧仍是绿色。
WARMUP_SECONDS = 20.0
WARMUP_TARGET_UTIL = 80.0
WARMUP_INTERVAL = 0.5
WARMUP_CONFIRM = 2
MAX_FILE_BYTES = 16 * 1024 * 1024
CAPTURE_RE = re.compile(r"^funnel_capture_[A-Za-z0-9._-]+\.json$")


class RecorderError(Exception):
    def __init__(self, message, status=400, code="record_failed"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def _iso(ts):
    try:
        return datetime.datetime.fromtimestamp(ts).astimezone().isoformat(
            timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return None


def _pair(a, b):
    a, b = str(a), str(b)
    return a + "|" + b if a <= b else b + "|" + a


def _finite(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


class DemoRecorder:
    def __init__(self, base_url=None, trace_path=None,
                 limitation_dir=None, index_path=None):
        self.base_url = (base_url or "http://127.0.0.1:%d" %
                         config.PORT).rstrip("/")
        self.trace_path = trace_path or TRACE_PATH
        self.limitation_dir = limitation_dir or LIMIT_DIR
        self.index_path = index_path or INDEX_PATH
        self._lock = threading.RLock()
        self._trace_meta = {}
        self._state = {
            "active": False, "stage": "idle", "started_at": None,
            "elapsed_s": 0.0, "active_flows": None, "error": "",
            "result": None,
        }
        self._thread = None

    # ---------------------------------------------------------------- HTTP
    def _http_json(self, method, path, body=None, timeout=10):
        url = self.base_url + path
        try:
            resp = requests.request(method, url, json=body, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError, OSError) as exc:
            raise RecorderError("Flask 自调用失败：%s" % exc, 502,
                                "recorder_http_failed")
        try:
            data = resp.json()
        except ValueError:
            data = None
        if not resp.ok:
            message = (data or {}).get("message") if isinstance(data, dict) else None
            raise RecorderError(message or ("HTTP %d" % resp.status_code),
                                resp.status_code, "recorder_http_failed")
        return data or {}

    def _stage(self, stage, active_flows=None, error=None):
        with self._lock:
            self._state["stage"] = stage
            if active_flows is not None:
                self._state["active_flows"] = active_flows
            if error is not None:
                self._state["error"] = error
            started = self._state.get("started_at")
            if started:
                self._state["elapsed_s"] = round(time.time() - started, 1)

    # ---------------------------------------------------------------- API
    def _validate_trace(self):
        """拒绝开场流量不足/缺少源主机的 trace，避免录出误导性回放。"""
        try:
            with open(self.trace_path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise RecorderError("funnel trace 读取失败：%s" % exc, 400,
                                "invalid_trace")
        flows = data.get("flows") if isinstance(data, dict) else None
        if not isinstance(flows, list) or not flows:
            raise RecorderError("funnel trace 没有 flows", 400,
                                "invalid_trace")
        expected = {str(host) for host in config.P3_SUPPORTED_HOSTS
                    if str(host) != CONGESTION_HOST} or {"h1", "h2", "h3"}
        early = []
        cover = {}
        for index, flow in enumerate(flows):
            if not isinstance(flow, dict):
                raise RecorderError("trace.flows[%d] 不是对象" % index, 400,
                                    "invalid_trace")
            dst = str(flow.get("dst") or "")
            if dst != CONGESTION_HOST:
                raise RecorderError(
                    "录制 trace 必须全部发往 %s（flows[%d] 的目的为 %r）"
                    % (CONGESTION_HOST, index, dst),
                    400, "trace_not_congesting")
            t = _finite(flow.get("t", 0.0))
            rate = _finite(flow.get("rate_mbps"))
            duration = _finite(flow.get("duration_s"))
            if (t is None or rate is None or duration is None or
                    t < 0 or rate <= 0 or duration <= 0):
                raise RecorderError(
                    "trace.flows[%d] 的 t/rate_mbps/duration_s 非法"
                    % index, 400, "invalid_trace")
            if t <= TRACE_START_WINDOW:
                src = str(flow.get("src") or "")
                early.append((src, rate))
                cover[src] = max(cover.get(src, 0.0), t + duration)
        sources = {src for src, _ in early}
        missing = sorted(expected - sources)
        if missing:
            raise RecorderError(
                "录制 trace 在开场 %g 秒内缺少源主机：%s（现有 %s）"
                % (TRACE_START_WINDOW, "、".join(missing),
                   "、".join(sorted(sources)) or "无"),
                400, "trace_not_congesting")
        offered = sum(rate for _, rate in early)
        if offered < MIN_OFFERED_MBPS:
            raise RecorderError(
                "录制 trace 开场合计仅 %.1f Mbps，低于打满 %s 接入链路"
                "所需的 %.1f Mbps，瓶颈不会稳定进入超卖"
                % (offered, CONGESTION_HOST, MIN_OFFERED_MBPS),
                400, "trace_not_congesting")
        required = RECORD_SECONDS + WARMUP_SECONDS
        short = sorted(src for src in expected
                       if cover.get(src, 0.0) < required)
        if short:
            raise RecorderError(
                "录制 trace 中 %s 的流量会在 %g 秒（预热 + 录制）"
                "结束前停止" % ("、".join(short), required),
                400, "trace_not_congesting")
        return {"sources": sorted(expected),
                "offered_mbps": round(offered, 3)}

    def start(self):
        with self._lock:
            if self._state["active"]:
                raise RecorderError("已有一个录制任务在进行", 409,
                                    "recorder_busy")
            if not os.path.isfile(self.trace_path):
                raise RecorderError("funnel trace 不存在：%s" % self.trace_path,
                                    400, "trace_not_found")
            self._trace_meta = self._validate_trace()
            self._state = {
                "active": True, "stage": "preflight",
                "started_at": time.time(), "elapsed_s": 0.0,
                "active_flows": None, "error": "", "result": None,
            }
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
            return self.status()

    def status(self):
        with self._lock:
            data = dict(self._state)
            if data.get("started_at") and data.get("active"):
                data["elapsed_s"] = round(time.time() -
                                          data["started_at"], 1)
            return {"ok": True, **data}

    def wait(self, timeout=180.0):
        end = time.time() + timeout
        while time.time() < end:
            if not self.status()["active"]:
                return self.status()
            time.sleep(0.2)
        raise RecorderError("录制超时", 504, "recorder_timeout")

    # ---------------------------------------------------------------- job
    def _run(self):
        traffic_started = False
        try:
            self._stage("preflight")
            health = agent_client.get_health()
            if health.get("rebuilding"):
                raise RecorderError("Mininet 正在重建，请稍后再录制", 409,
                                    "agent_rebuilding")
            # 先停掉现有压测，避免引擎 already_running / 旧流干扰
            try:
                p3_client.traffic_stop()
            except p3_client.P3Error:
                pass
            self._wait_active_zero(8.0)

            self._stage("applying")
            job = self._http_json("POST", "/api/topology/apply",
                                  {"source_file": FUNNEL_SPEC}, timeout=20)
            job_id = job.get("job_id")
            if not job_id:
                raise RecorderError("应用 funnel 失败：没有返回 job_id", 500,
                                    "apply_failed")
            self._wait_apply(job_id)
            try:
                spec = normalize_spec(json.loads(
                    (config.SPEC_DIR / FUNNEL_SPEC).read_text(
                        encoding="utf-8")))
            except Exception as exc:
                raise RecorderError("读取 funnel spec 失败：%s" % exc, 500,
                                    "spec_failed")

            self._stage("validating")
            # 录制模式允许非基线拓扑；启动后仍会严格检查 active_flows>0。
            validation = agent_client.validate_p3(allow_non_baseline=True)
            if not validation.get("p3_ready"):
                raise RecorderError(
                    "P3 录制前校验失败：%s" % validation.get("reason", "未知"),
                    409, "p3_not_ready")

            self._stage("starting_traffic")
            p3_client.traffic_start({
                "profile": "small",
                "trace": self.trace_path,
            })
            traffic_started = True
            expected_sources = self._trace_meta.get("sources") or []
            if not self._wait_flows_started(12.0, expected_sources):
                raise RecorderError(
                    "P3 引擎没有建立完整活跃流（期望 %s 同时发送；"
                    "常见原因：动态重建后路由图缺少 h1..h4，"
                    "需以 funnel 为启动基线）"
                    % ("、".join(expected_sources) or "全部源主机"),
                    409, "no_active_flows")
            self._stage("waiting_congestion",
                        active_flows=len(expected_sources) or None)
            self._wait_congestion(WARMUP_SECONDS)
            self._stage("recording")
            samples = self._sample_phase()
            if not samples:
                raise RecorderError("录制期间没有采到链路利用率", 502,
                                    "no_samples")
            self._stage("stopping")
            try:
                p3_client.traffic_stop()
            except p3_client.P3Error:
                pass
            tail = self._tail_phase()
            samples.extend(tail)
            self._stage("verifying")
            if not self._wait_active_zero(12.0):
                raise RecorderError("停止压测后仍有活跃流，录制未保存", 502,
                                    "stop_timeout")

            # 录制模式临时放行非基线拓扑；结束前恢复普通基线校验，
            # 避免 p3_ready=true 残留导致 T27 在非基线拓扑上继续压测。
            self._reset_validation()
            self._stage("packaging")
            payload = self._build_payload(spec, samples)
            target = self._write_capture(payload)
            self._update_index(payload, target.name)
            with self._lock:
                self._state.update({
                    "active": False, "stage": "done", "error": "",
                    "active_flows": 0,
                    "result": {
                        "url": "/static/data/p3_showcase/limitation/" +
                               target.name,
                        "file": target.name,
                        "duration_s": payload["duration_s"],
                        "samples": len(payload["samples"]),
                        "summary": payload["summary"],
                        "min_cut_link": payload["min_cut_link"],
                        "topology_id": "p3_funnel_single_sink",
                    },
                })
        except Exception as exc:
            if traffic_started:
                try:
                    p3_client.traffic_stop()
                except Exception:
                    pass
            self._reset_validation()
            with self._lock:
                self._state.update({
                    "active": False, "stage": "failed",
                    "error": getattr(exc, "message", str(exc)),
                })

    def _reset_validation(self):
        try:
            agent_client.validate_p3()
        except Exception:
            pass

    # ---------------------------------------------------------------- steps
    def _wait_apply(self, job_id):
        end = time.time() + 120.0
        while time.time() < end:
            data = self._http_json(
                "GET", "/api/topology/apply/" +
                requests.utils.quote(job_id, safe=""), timeout=10)
            status = data.get("status")
            if status == "done":
                return data
            if status == "failed":
                raise RecorderError(
                    "funnel 重建失败：%s" % (data.get("error") or "未知"),
                    500, "apply_failed")
            self._stage("applying")
            time.sleep(1.0)
        raise RecorderError("funnel 重建超时", 504, "apply_timeout")

    def _wait_flows_started(self, timeout, sources=None):
        wanted = {str(src) for src in (sources or [])}
        end = time.time() + timeout
        while time.time() < end:
            try:
                status = p3_client.traffic_status()
            except p3_client.P3Error:
                status = {}
            active = int(status.get("active_flows") or 0)
            flows = status.get("flows") or []
            active_sources = {str(flow.get("src")) for flow in flows
                              if isinstance(flow, dict) and flow.get("src")}
            self._stage("starting_traffic", active_flows=active)
            if active > 0 and (not wanted or flows and
                               wanted <= active_sources):
                return True
            errors = status.get("errors") or []
            if errors and int(status.get("totals", {}).get("started") or 0) == 0:
                # 流启动错误也可能稍后重试，继续等到超时
                pass
            time.sleep(0.5)
        return False

    def _wait_congestion(self, timeout):
        """等 P3 的 EWMA 利用率真正收敛到超卖区间再开始录制窗口。"""
        end = time.time() + timeout
        hits = 0
        last = None
        while time.time() < end:
            try:
                metrics = p3_client.metrics_current()
            except p3_client.P3Error:
                metrics = {}
            last = _finite(metrics.get("max_util"))
            active = metrics.get("active_flows")
            try:
                active = int(active) if active is not None else None
            except (TypeError, ValueError):
                active = None
            self._stage("waiting_congestion", active_flows=active)
            if last is not None and last >= WARMUP_TARGET_UTIL:
                hits += 1
                if hits >= WARMUP_CONFIRM:
                    return last
            else:
                hits = 0
            time.sleep(WARMUP_INTERVAL)
        raise RecorderError(
            "等待 %g 秒后瓶颈仍未达到 %g%%（当前最大利用率 %s），"
            "录制已取消，避免保存低负载回放"
            % (timeout, WARMUP_TARGET_UTIL,
               "%.1f%%" % last if last is not None else "—"),
            504, "congestion_not_reached")

    def _sample_once(self, t):
        metrics = {}
        topology = {}
        try:
            metrics = p3_client.metrics_current()
        except p3_client.P3Error:
            pass
        try:
            topology = p3_client.topology()
        except p3_client.P3Error:
            pass
        links = {}
        for entry in topology.get("links") or []:
            a, b = entry.get("src"), entry.get("dst")
            if not a or not b:
                continue
            links[_pair(a, b)] = _finite(entry.get("utilization"))
        max_util = _finite(metrics.get("max_util"))
        avg_util = _finite(metrics.get("avg_util"))
        values = [v for v in links.values() if v is not None]
        if max_util is None and values:
            max_util = max(values)
        if avg_util is None and values:
            avg_util = sum(values) / len(values)
        active = metrics.get("active_flows")
        try:
            active = int(active) if active is not None else None
        except (TypeError, ValueError):
            active = None
        return {
            "t": round(t, 3),
            "ts": metrics.get("ts"),
            "max_util": max_util,
            "avg_util": avg_util,
            "active_flows": active,
            "links": links,
        }

    def _sample_phase(self):
        samples = []
        start = time.time()
        while time.time() - start < RECORD_SECONDS:
            t = time.time() - start
            sample = self._sample_once(t)
            samples.append(sample)
            self._stage("recording", active_flows=sample.get("active_flows"))
            time.sleep(SAMPLE_INTERVAL)
        return samples

    def _tail_phase(self):
        samples = []
        start = time.time()
        while time.time() - start < TAIL_SECONDS:
            t = RECORD_SECONDS + (time.time() - start)
            sample = self._sample_once(t)
            samples.append(sample)
            self._stage("tail", active_flows=sample.get("active_flows"))
            time.sleep(SAMPLE_INTERVAL)
        return samples

    def _wait_active_zero(self, timeout):
        end = time.time() + timeout
        while time.time() < end:
            try:
                status = p3_client.traffic_status()
            except p3_client.P3Error:
                status = {}
            active = int(status.get("active_flows") or 0)
            self._stage(self._state.get("stage") or "waiting",
                        active_flows=active)
            if active == 0 and not status.get("running"):
                return True
            time.sleep(0.5)
        return False

    # ---------------------------------------------------------------- data
    def _build_payload(self, spec, samples):
        values_max = [s["max_util"] for s in samples
                      if s.get("max_util") is not None]
        values_avg = [s["avg_util"] for s in samples
                      if s.get("avg_util") is not None]
        values_active = [s["active_flows"] for s in samples
                         if s.get("active_flows") is not None]
        peak_by_link = {}
        peak_t = {}
        for sample in samples:
            for key, value in (sample.get("links") or {}).items():
                if value is None:
                    continue
                if value > peak_by_link.get(key, -1):
                    peak_by_link[key] = value
                    peak_t[key] = sample.get("t")
        bottleneck = None
        if peak_by_link:
            key = max(peak_by_link, key=peak_by_link.get)
            a, b = key.split("|")
            bottleneck = {"a": a, "b": b,
                          "peak_util": peak_by_link[key],
                          "at_t": peak_t.get(key)}
        # h4 接入链路：单出口 min-cut
        min_cut = None
        for link in spec.get("links") or []:
            if "h4" not in (link.get("a"), link.get("b")):
                continue
            key = _pair(link["a"], link["b"])
            min_cut = {
                "a": link["a"], "b": link["b"],
                "capacity_mbps": link.get("bw"),
                "peak_util": peak_by_link.get(key),
                "at_t": peak_t.get(key),
            }
            break
        try:
            strategy = (p3_client.algo_status() or {}).get("strategy")
        except p3_client.P3Error:
            strategy = None
        now = time.time()
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
        capture_id = "funnel_capture_%s-%06d" % (
            stamp, int((now * 1000000) % 1000000))
        return {
            "version": 1,
            "id": capture_id,
            "source": "live_recording",
            "notice": "真实 all→h4 拥堵录制 · 非实时回放",
            "topology_id": "p3_funnel_single_sink",
            "topology_name": spec.get("name"),
            "topology_signature": topology_signature(spec),
            "spec": spec,
            "strategy": strategy,
            "label": "真实 funnel 拥堵录制（all→h4）",
            "captured_at": _iso(now),
            "duration_s": round(samples[-1]["t"], 3) if samples else 0,
            "sample_interval_s": SAMPLE_INTERVAL,
            "trace": {
                "file": os.path.basename(self.trace_path),
                "sources": self._trace_meta.get("sources"),
                "offered_mbps": self._trace_meta.get("offered_mbps"),
            },
            "samples": samples,
            "summary": {
                "samples": len(samples),
                "peak_max_util": max(values_max) if values_max else None,
                "mean_max_util": (sum(values_max) / len(values_max)
                                  if values_max else None),
                "mean_avg_util": (sum(values_avg) / len(values_avg)
                                  if values_avg else None),
                "active_flows_peak": max(values_active) if values_active else None,
            },
            "bottleneck": bottleneck,
            "min_cut_link": min_cut,
        }

    def _write_capture(self, payload):
        os.makedirs(self.limitation_dir, exist_ok=True)
        target = self.limitation_dir / (payload["id"] + ".json")
        if target.exists():
            raise RecorderError("录制文件已存在，拒绝覆盖", 409,
                                "capture_exists")
        body = json.dumps(payload, ensure_ascii=False,
                          separators=(",", ":")).encode()
        if len(body) > MAX_FILE_BYTES:
            raise RecorderError("录制文件超过大小上限", 413,
                                "capture_too_large")
        tmp = target.with_suffix(target.suffix + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(body)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
        return target

    def _update_index(self, payload, filename):
        with open(self.index_path, encoding="utf-8") as fh:
            index = json.load(fh)
        changed = False
        for topo in index.get("topologies") or []:
            if topo.get("id") != "p3_funnel_single_sink":
                continue
            topo.setdefault("capabilities", {})["limitation"] = True
            topo["limitation"] = {
                "file": "limitation/" + filename,
                "label": payload["label"],
                "source": "local",
                "strategy": payload.get("strategy"),
                "captured_at": payload.get("captured_at"),
            }
            changed = True
            break
        if not changed:
            raise RecorderError("index.json 中没有 funnel 拓扑条目", 500,
                                "index_invalid")
        tmp = self.index_path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(index, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.index_path)


_recorder = None
_recorder_lock = threading.Lock()


def get_recorder():
    global _recorder
    with _recorder_lock:
        if _recorder is None:
            _recorder = DemoRecorder()
        return _recorder
