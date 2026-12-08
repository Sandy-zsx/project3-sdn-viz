#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T34：压测运行采集服务。

真实数据来源只有 P3：
  - /api/metrics/current   （max/avg utilization、active_flows、ts）
  - /api/topology          （逐链路 utilization/capacity/tx/rx/status）
  - /api/traffic/status    （running/active_flows，用于检测引擎停止）
  - /api/algo/status       （当前策略）

浏览器关闭不影响采集：采样线程独立运行，stop / 拓扑重建 / 引擎停止时
finalize 并原子写入 captures/。不生成任何模拟样本。
"""
import datetime
import hashlib
import json
import os
import re
import threading
import time

import config
from backend import p3_client
from topology_spec import topology_signature

CAPTURE_ID_RE = re.compile(r"^cap_[A-Za-z0-9_-]{6,80}$")
MAX_CAPTURE_BYTES = 16 * 1024 * 1024
MAX_SAMPLES = 3600
SAMPLE_INTERVAL = 2.0
ALLOWED_LABELS = ("heavy", "light", "custom")
MAX_NOTE = 200
# 与展示页/实时页的空闲阈值一致：峰值不超过 0.05% 的链路视为未承载流量。
ACTIVE_LINK_PEAK_PCT = 0.05


class CaptureError(Exception):
    def __init__(self, message, status=400, code="capture_error"):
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


def _finite(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _link_key(a, b):
    a, b = str(a), str(b)
    return (a + "-" + b) if a <= b else (b + "-" + a)


def _trace_hash(trace):
    if not isinstance(trace, dict):
        return None
    flows = trace.get("flows")
    if not isinstance(flows, list):
        return None
    normalized = []
    for flow in flows:
        if not isinstance(flow, dict):
            continue
        normalized.append({
            "t": flow.get("t"),
            "src": flow.get("src"),
            "dst": flow.get("dst"),
            "rate_mbps": flow.get("rate_mbps"),
            "duration_s": flow.get("duration_s"),
        })
    if not normalized:
        return None
    payload = json.dumps(normalized, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False).encode()
    return hashlib.sha256(payload).hexdigest()


def _hop_stats(flows):
    """从 P3 活跃流的路由结果取跳数；不是端口统计，也不是伪造值。"""
    hops = []
    switch_hops = []
    for flow in (flows or {}).values():
        if not isinstance(flow, dict):
            continue
        if flow.get("hops") is not None:
            hops.append(float(flow["hops"]))
        if flow.get("switch_hops") is not None:
            switch_hops.append(float(flow["switch_hops"]))
    return {
        "mean_hops": (round(sum(hops) / len(hops), 3) if hops else None),
        "mean_switch_hops": (round(sum(switch_hops) / len(switch_hops), 3)
                             if switch_hops else None),
        "hops_source": "live_route" if hops else None,
        "flows_seen": len(flows or {}),
    }


def _link_peaks(samples):
    """每条物理链路在整次采集中的利用率峰值。"""
    peaks = {}
    for sample in samples or []:
        links = sample.get("links") or {}
        for key, entry in links.items():
            if isinstance(entry, dict):
                value = _finite(entry.get("utilization"))
            else:
                value = _finite(entry)
            if value is None:
                continue
            if value > peaks.get(key, -1e18):
                peaks[key] = value
    return peaks


def _mean_link_peak(samples):
    peaks = _link_peaks(samples)
    if not peaks:
        return None
    return round(sum(peaks.values()) / len(peaks), 3)


def _active_link_stats(samples):
    """只统计峰值超过空闲阈值的链路，再对活跃链路峰值求平均。"""
    peaks = _link_peaks(samples)
    active = [value for value in peaks.values()
              if value > ACTIVE_LINK_PEAK_PCT]
    return {
        "mean_active_link_peak_util": (
            round(sum(active) / len(active), 3) if active else None),
        "active_links": len(active),
    }


def _summary(samples, duration_s):
    maxes = [s["max_util"] for s in samples
             if s.get("max_util") is not None]
    avgs = [s["avg_util"] for s in samples
            if s.get("avg_util") is not None]
    actives = [s.get("active_flows") for s in samples
               if s.get("active_flows") is not None]
    active_links = _active_link_stats(samples)
    return {
        "samples": len(samples),
        "duration_s": round(duration_s, 3),
        "peak_max_util": max(maxes) if maxes else None,
        "mean_max_util": (sum(maxes) / len(maxes)) if maxes else None,
        "mean_avg_util": (sum(avgs) / len(avgs)) if avgs else None,
        # 全部链路峰值平均；保留作参考。
        "mean_link_peak_util": _mean_link_peak(samples),
        # 对比页使用：只统计有流量的链路，再对峰值求平均。
        "mean_active_link_peak_util":
            active_links["mean_active_link_peak_util"],
        "active_links": active_links["active_links"],
        "mean_hops": None,          # 由 _finalize_locked 从路由结果补齐
        "mean_switch_hops": None,
        "active_flows_peak": max(actives) if actives else None,
        "valid": bool(actives and max(actives) > 0),
    }


class CaptureService:
    def __init__(self, directory=None, sample_interval=SAMPLE_INTERVAL,
                 spec_getter=None, topology_getter=None,
                 metrics_getter=None, status_getter=None,
                 algo_getter=None, clock=None, sleep=None):
        self.directory = directory or config.CAPTURE_DIR
        self.sample_interval = float(sample_interval)
        self._spec_getter = spec_getter or self._default_spec
        self._topology_getter = topology_getter or p3_client.topology
        self._metrics_getter = metrics_getter or p3_client.metrics_current
        self._status_getter = status_getter or p3_client.traffic_status
        self._algo_getter = algo_getter or p3_client.algo_status
        self._clock = clock or time.time
        self._sleep = sleep or time.sleep
        self._lock = threading.RLock()
        self._active = None
        self._last = None
        self._thread = None
        self._stop_event = None

    @staticmethod
    def _default_spec():
        from backend.topology_service import get_service
        return get_service().get_spec()

    # ---------------------------------------------------------------- start
    def start(self, label, note, params=None, trace=None):
        label = str(label or "custom").strip().lower()
        if label not in ALLOWED_LABELS:
            label = "custom"
        note = str(note or "").strip()[:MAX_NOTE]
        with self._lock:
            if self._active:
                self._finalize_locked(self._active, "superseded")
            now = self._clock()
            spec = self._spec_getter()
            try:
                topology = self._topology_getter()
            except Exception:
                topology = {}
            try:
                algo = self._algo_getter()
            except Exception:
                algo = {}
            strategy = algo.get("strategy") if isinstance(algo, dict) else None
            capture_id = "cap_" + time.strftime(
                "%Y%m%d-%H%M%S", time.localtime(now)) + \
                "-%06d" % int((now * 1000000) % 1000000)
            state = {
                "version": 1,
                "id": capture_id,
                "source": "local",
                "label": label,
                "note": note,
                "strategy": strategy,
                "topology_name": spec.get("name"),
                "topology_signature": topology_signature(spec),
                "spec": spec,
                "params": params or {},
                "trace_hash": _trace_hash(trace),
                "started_at": _iso(now),
                "started_ts": now,
                "samples": [],
                "active_flows_first": topology.get("active_flows"),
                "reason": None,
                "_flows": {},
                "_saw_running": False,
                "_empty_streak": 0,
                "_closed": False,
            }
            self._active = state
            self._stop_event = threading.Event()
            self._thread = threading.Thread(
                target=self._run, args=(state, self._stop_event),
                daemon=True)
            self._thread.start()
            return self._public_meta(state, include_samples=False)

    def _run(self, state, stop_event):
        self._sample_once(state)
        while not stop_event.wait(self.sample_interval):
            if state.get("_closed"):
                return
            self._sample_once(state)
            with self._lock:
                if state.get("_closed"):
                    return
                if len(state["samples"]) >= MAX_SAMPLES:
                    self._finalize_locked(state, "sample_limit")
                    return
                running, active = self._engine_state()
                if running or (active or 0) > 0:
                    state["_saw_running"] = True
                    state["_empty_streak"] = 0
                elif state["_saw_running"]:
                    state["_empty_streak"] += 1
                    if state["_empty_streak"] >= 3:
                        self._finalize_locked(state, "engine_stopped")
                        return

    def _engine_state(self):
        try:
            status = self._status_getter() or {}
        except Exception:
            status = {}
        active = _finite(status.get("active_flows"))
        return bool(status.get("running")), int(active or 0)

    def _sample_once(self, state):
        now = self._clock()
        try:
            metrics = self._metrics_getter() or {}
        except Exception as exc:
            metrics = {"_error": str(exc)}
        try:
            topology = self._topology_getter() or {}
        except Exception as exc:
            topology = {"_error": str(exc)}
        try:
            status = self._status_getter() or {}
        except Exception:
            status = {}
        links = {}
        for entry in topology.get("links") or []:
            if not isinstance(entry, dict):
                continue
            a, b = entry.get("src"), entry.get("dst")
            if not a or not b:
                continue
            links[_link_key(a, b)] = {
                "a": str(a), "b": str(b),
                "utilization": _finite(entry.get("utilization")),
                "capacity_mbps": _finite(entry.get("capacity_mbps")),
                "tx_bps": _finite(entry.get("tx_bps")),
                "rx_bps": _finite(entry.get("rx_bps")),
                "status": entry.get("status"),
            }
        max_util = _finite(metrics.get("max_util",
                                        metrics.get("max_utilization")))
        avg_util = _finite(metrics.get("avg_util",
                                        metrics.get("avg_utilization")))
        if max_util is None or avg_util is None:
            values = [x["utilization"] for x in links.values()
                      if x["utilization"] is not None]
            if max_util is None and values:
                max_util = max(values)
            if avg_util is None and values:
                avg_util = sum(values) / len(values)
        active = metrics.get("active_flows")
        try:
            active = int(active) if active is not None else None
        except (TypeError, ValueError):
            active = None
        sample = {
            "t": round(now - state["started_ts"], 3),
            "ts": metrics.get("ts", now),
            "max_util": max_util,
            "avg_util": avg_util,
            "active_flows": active,
            "links": links,
        }
        if metrics.get("_error"):
            sample["metrics_error"] = metrics["_error"]
        if topology.get("_error"):
            sample["topology_error"] = topology["_error"]
        with self._lock:
            if not state.get("_closed"):
                state["samples"].append(sample)
                for flow in status.get("flows") or []:
                    if not isinstance(flow, dict):
                        continue
                    flow_id = flow.get("flow_id")
                    if not flow_id:
                        continue
                    switch_path = flow.get("switch_path") or []
                    hops = flow.get("hops")
                    if hops is None and switch_path:
                        hops = max(0, len(switch_path) - 1)
                    state["_flows"][str(flow_id)] = {
                        "hops": hops,
                        "switch_hops": len(switch_path) if switch_path else None,
                    }
        return sample

    # ---------------------------------------------------------------- stop
    def stop(self, reason="traffic_stop"):
        with self._lock:
            state = self._active
            if not state:
                return None
            state["_closed"] = True
            event = self._stop_event
            thread = self._thread
        if event:
            event.set()
        if thread and thread is not threading.current_thread():
            thread.join(timeout=5.0)
        with self._lock:
            if self._active is state:
                self._finalize_locked(state, reason)
            return self._last

    def _finalize_locked(self, state, reason):
        if self._active is not state:
            return
        state["_closed"] = True
        if self._stop_event:
            self._stop_event.set()
        now = self._clock()
        duration = max(0.0, now - state["started_ts"])
        state["ended_at"] = _iso(now)
        state["duration_s"] = round(duration, 3)
        state["reason"] = reason
        state["summary"] = _summary(state["samples"], duration)
        state["summary"].update(_hop_stats(state.get("_flows") or {}))
        self._active = None
        meta = self._public_meta(state, include_samples=True)
        try:
            self._write(meta)
        except OSError as exc:
            meta["write_error"] = str(exc)
        self._last = self._public_meta(meta, include_samples=False)
        return self._last

    def _write(self, meta):
        os.makedirs(self.directory, exist_ok=True)
        payload = json.dumps(meta, ensure_ascii=False,
                             separators=(",", ":")).encode()
        if len(payload) > MAX_CAPTURE_BYTES:
            meta = dict(meta)
            meta["samples"] = []
            meta["summary"] = dict(meta.get("summary") or {})
            meta["summary"]["truncated"] = True
            meta["write_error"] = "采集样本超过大小上限，已截断样本"
            payload = json.dumps(meta, ensure_ascii=False,
                                 separators=(",", ":")).encode()
        base = os.path.join(self.directory, meta["id"] + ".json")
        flags = (os.O_WRONLY | os.O_CREAT | os.O_EXCL
                 | getattr(os, "O_NOFOLLOW", 0))
        for attempt in range(1, 51):
            target = base if attempt == 1 else \
                os.path.join(self.directory,
                             "%s-%d.json" % (meta["id"], attempt))
            try:
                fd = os.open(target, flags, 0o644)
            except FileExistsError:
                continue
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(payload)
                    fh.flush()
                    os.fsync(fh.fileno())
            except Exception:
                try:
                    os.unlink(target)
                except OSError:
                    pass
                raise
            meta["file"] = os.path.basename(target)
            return target
        raise OSError("无法创建采集文件（重名过多）")

    # ---------------------------------------------------------------- files
    def _meta(self, item):
        keys = ("id", "source", "label", "strategy", "topology_name",
                "topology_signature", "started_at", "ended_at",
                "duration_s", "note", "params", "trace_hash", "summary",
                "reason", "file")
        meta = {k: item.get(k) for k in keys}
        summary = meta.get("summary")
        if isinstance(summary, dict):
            changed = "valid" not in summary
            if changed:
                summary = dict(summary)
                summary["valid"] = bool(summary.get("active_flows_peak") or 0)
            samples = item.get("samples") or []
            if samples and ("mean_link_peak_util" not in summary or
                            "mean_active_link_peak_util" not in summary):
                summary = dict(summary) if summary is meta.get("summary") else summary
                if "mean_link_peak_util" not in summary:
                    summary["mean_link_peak_util"] = _mean_link_peak(samples)
                if "mean_active_link_peak_util" not in summary:
                    summary.update(_active_link_stats(samples))
                changed = True
            if changed:
                meta["summary"] = summary
        return meta

    def _public_meta(self, item, include_samples=False):
        meta = self._meta(item)
        if include_samples:
            meta["spec"] = item.get("spec")
            meta["samples"] = item.get("samples") or []
        return meta

    def _iter_files(self):
        try:
            entries = list(os.scandir(self.directory))
        except OSError:
            return []
        for entry in entries:
            name = entry.name
            if not name.endswith(".json") or not name.startswith("cap_"):
                continue
            if not CAPTURE_ID_RE.match(name[:-5]):
                continue
            try:
                if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                    continue
                if entry.stat(follow_symlinks=False).st_size > MAX_CAPTURE_BYTES:
                    continue
            except OSError:
                continue
            yield entry

    def list_captures(self, signature=None, limit=100):
        items = []
        for entry in self._iter_files():
            try:
                with open(entry.path, encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError, UnicodeDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            if signature and data.get("topology_signature") != signature:
                continue
            data.setdefault("file", entry.name)
            items.append(self._meta(data))
        items.sort(key=lambda x: x.get("started_at") or "", reverse=True)
        return items[:max(1, int(limit))]

    def get_capture(self, capture_id):
        if not CAPTURE_ID_RE.match(str(capture_id or "")):
            raise CaptureError("采集 ID 不合法", 400, "invalid_capture_id")
        path = os.path.join(self.directory, capture_id + ".json")
        try:
            real = os.path.realpath(path)
            base = os.path.realpath(self.directory)
            if not real.startswith(base + os.sep):
                raise CaptureError("采集 ID 不合法", 400,
                                   "invalid_capture_id")
            if os.path.islink(path):
                raise CaptureError("采集文件不可读", 404, "capture_not_found")
            stat = os.stat(path)
            if stat.st_size > MAX_CAPTURE_BYTES:
                raise CaptureError("采集文件超过大小上限", 413,
                                   "capture_too_large")
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            raise CaptureError("采集不存在", 404, "capture_not_found")
        except CaptureError:
            raise
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise CaptureError("采集读取失败：%s" % exc, 500,
                               "capture_read_failed")
        if not isinstance(data, dict):
            raise CaptureError("采集文件格式错误", 500,
                               "capture_read_failed")
        data.setdefault("source", "local")
        data["file"] = os.path.basename(path)
        return data

    def status(self):
        with self._lock:
            active = self._active
            active_meta = self._public_meta(active) if active else None
            if active:
                active_meta["samples"] = len(active["samples"])
            return {
                "ok": True,
                "active": active_meta,
                "last": self._last,
            }

    def datasets(self, signature=None):
        items = self.list_captures(signature=signature, limit=1000)
        out = []
        for item in items:
            out.append({
                "id": item["id"],
                "source": "local",
                "label": item.get("label"),
                "strategy": item.get("strategy"),
                "topology_name": item.get("topology_name"),
                "signature": item.get("topology_signature"),
                "started_at": item.get("started_at"),
                "ended_at": item.get("ended_at"),
                "duration_s": item.get("duration_s"),
                "note": item.get("note"),
                "params": item.get("params"),
                "summary": item.get("summary"),
                "url": "/api/captures/" + item["id"],
            })
        return out

    def topologies(self):
        groups = {}
        for item in self.list_captures(limit=1000):
            sig = item.get("topology_signature")
            if not sig:
                continue
            group = groups.setdefault(sig, {
                "signature": sig,
                "name": item.get("topology_name") or sig,
                "captures": 0,
                "labels": {},
            })
            group["captures"] += 1
            label = item.get("label") or "custom"
            group["labels"][label] = group["labels"].get(label, 0) + 1
        return {"ok": True,
                "topologies": sorted(groups.values(),
                                     key=lambda x: x["name"])}


_capture_service = None
_capture_lock = threading.Lock()


def get_capture_service():
    global _capture_service
    with _capture_lock:
        if _capture_service is None:
            _capture_service = CaptureService()
        return _capture_service
