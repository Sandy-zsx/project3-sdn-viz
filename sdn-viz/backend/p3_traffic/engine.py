# -*- coding: utf-8 -*-
"""真实流量引擎（M4-02 ~ M4-04 / M4-07）。

职责
----
- 泊松到达：到达间隔 ~ Exp(mean_interarrival_s)；
- 负指数时长：duration ~ Exp(mean_duration_s)；速率 ~ U(flow_rate_min, max)；
- 源/目的从真实主机列表中随机取两台不同主机；
- 每条流先 ``POST /api/route``（控制器选路 + 下发流表），再用返回的
  ``udp_dst`` 在 Mininet 命名空间内启动 iperf2 server/client；
- 到期或进程提前退出时，kill 进程、``DELETE /api/route/<flow_id>``、
  释放端口，绝不依赖 iperf 自己退出。

为什么流表端口由控制器返回
--------------------------
控制器分配 ``udp_dst`` 并把它写进 OpenFlow match；iperf 必须用同一个端口，
否则数据包匹配不到 priority-200 规则。引擎只维护端口池并把候选端口随
``/api/route`` 一起提交，控制器返回后以返回值为准。

本模块不 import Mininet/Ryu；``hosts`` 只需要提供 ``popen(cmd, **kwargs)``
和 ``ip`` 属性，因此单测可以用假主机，真机由 ``run_project3.py`` 注入。
"""

from __future__ import annotations

import json
import logging
import math
import os
import random
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from . import config
from .process_manager import ProcessManager

FLOW_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_ERROR_LIMIT = 100
_KNOWN_OPTIONS = {
    "profile", "seed", "mean_interarrival_s", "mean_duration_s",
    "flow_rate_mbps", "max_concurrent_flows", "trace", "scenario",
    "startup_grace_s",
}


class EngineError(Exception):
    """可直接映射为 HTTP 状态码的引擎错误。"""

    def __init__(self, code, message, status=400):
        super(EngineError, self).__init__(message)
        self.code = code
        self.message = message
        self.status = status


class RouteClientError(Exception):
    def __init__(self, code, message, status=503):
        super(RouteClientError, self).__init__(message)
        self.code = code
        self.message = message
        self.status = status


# --------------------------------------------------------------------------
# 采样与端口池（纯函数，便于统计检验）
# --------------------------------------------------------------------------
def sample_interarrival(rng, mean_s):
    """泊松过程的到达间隔：Exp(1/mean)。"""
    return rng.expovariate(1.0 / float(mean_s))


def sample_duration(rng, mean_s):
    """负指数流持续时间：Exp(1/mean)。"""
    return rng.expovariate(1.0 / float(mean_s))


def sample_rate(rng, bounds):
    return rng.uniform(float(bounds[0]), float(bounds[1]))


def choose_hosts(rng, hosts):
    """返回两台不同的主机名。"""
    names = list(hosts)
    if len(names) < 2:
        raise EngineError("not_enough_hosts", "至少需要 2 台主机", 400)
    return tuple(rng.sample(names, 2))


class UdpPortPool(object):
    """UDP 端口池；支持引擎预设端口，也接受控制器返回的端口。"""

    def __init__(self, low=None, high=None):
        self.low = config.IPERF_UDP_PORT_MIN if low is None else int(low)
        self.high = config.IPERF_UDP_PORT_MAX if high is None else int(high)
        if self.high < self.low:
            raise ValueError("UDP 端口范围非法：%s-%s" % (self.low, self.high))
        self._cursor = self.low - 1
        self._used = set()
        self._lock = threading.Lock()

    @property
    def in_use(self):
        with self._lock:
            return len(self._used)

    def acquire(self):
        with self._lock:
            span = self.high - self.low + 1
            for _ in range(span):
                self._cursor += 1
                if self._cursor > self.high:
                    self._cursor = self.low
                if self._cursor not in self._used:
                    self._used.add(self._cursor)
                    return self._cursor
        raise EngineError("udp_port_exhausted",
                          "UDP 端口池 %d-%d 已耗尽" % (self.low, self.high), 503)

    def claim(self, port):
        """占用一个指定端口；已占用则抛错。"""
        port = int(port)
        if port < 1 or port > 65535:
            raise EngineError("invalid_udp_port", "UDP 端口越界：%d" % port, 400)
        with self._lock:
            if port in self._used:
                raise EngineError("udp_port_in_use",
                                  "UDP 端口已被占用：%d" % port, 409)
            self._used.add(port)
        return port

    def release(self, port):
        if port is None:
            return
        with self._lock:
            self._used.discard(int(port))


# --------------------------------------------------------------------------
# 控制器 HTTP 客户端
# --------------------------------------------------------------------------
class HttpRouteClient(object):
    """调用 Ryu ``/api/route`` 的薄客户端（只用标准库）。"""

    def __init__(self, base=None, timeout=3.0, logger=None):
        self.base = (base or "http://127.0.0.1:%d" % config.API_PORT).rstrip("/")
        self.timeout = float(timeout)
        self.logger = logger or logging.getLogger("p3.traffic.route")

    def _request(self, method, path, body=None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                raw = resp.read()
                return resp.status, self._decode(raw)
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            payload = self._decode(raw)
            if not isinstance(payload, dict):
                payload = {}
            code = payload.get("error", "route_http_error")
            message = payload.get("message", raw.decode("utf-8", "replace"))
            raise RouteClientError(code, message, exc.code)
        except (urllib.error.URLError, OSError) as exc:
            raise RouteClientError(
                "controller_unavailable",
                "无法连接控制器 %s：%s" % (self.base, exc), 503)

    @staticmethod
    def _decode(raw):
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            return {"raw": raw.decode("utf-8", "replace")}

    def route(self, flow_id, src, dst, rate_mbps, duration_s, udp_dst=None):
        body = {
            "flow_id": flow_id,
            "src": src,
            "dst": dst,
            "rate_mbps": float(rate_mbps),
            "duration_s": float(duration_s),
        }
        if udp_dst is not None:
            body["udp_dst"] = int(udp_dst)
        status, payload = self._request("POST", "/api/route", body)
        if status != 200 or not payload.get("ok"):
            raise RouteClientError(
                payload.get("error", "route_failed"),
                payload.get("message", "控制器拒绝了路由请求"), status)
        return payload

    def delete(self, flow_id):
        path = "/api/route/%s" % urllib.parse.quote(str(flow_id), safe="")
        try:
            status, payload = self._request("DELETE", path)
        except RouteClientError as exc:
            if exc.status == 404:
                return False
            raise
        return status == 200 and bool(payload.get("ok"))


# --------------------------------------------------------------------------
# 单流生命周期
# --------------------------------------------------------------------------
def _host_ip(host):
    value = getattr(host, "ip", None)
    if callable(value):
        value = value()
    if not value:
        raise EngineError("host_ip_unknown", "主机没有可用 IP", 503)
    return str(value).split("/")[0]


def _safe_name(value):
    return re.sub(r"[^A-Za-z0-9_.:-]", "_", str(value))


class FlowLifecycle(object):
    """一次「route -> server -> client -> deadline -> cleanup」。"""

    def __init__(self, hosts, route_client, process_manager, port_pool,
                 logger=None, clock=None, sleeper=None, log_dir=None,
                 iperf_bin=None, startup_grace_s=None):
        self.hosts = hosts
        self.route_client = route_client
        self.process_manager = process_manager
        self.port_pool = port_pool
        self.logger = logger or logging.getLogger("p3.traffic.flow")
        self.clock = clock or time.monotonic
        self.sleeper = sleeper or time.sleep
        self.log_dir = log_dir or config.LOGS_DIR
        self.iperf_bin = iperf_bin or config.IPERF_BIN
        self.startup_grace_s = (
            config.IPERF_STARTUP_GRACE_S if startup_grace_s is None
            else float(startup_grace_s))
        os.makedirs(self.log_dir, exist_ok=True)

    def _log_path(self, flow_id, role):
        return os.path.join(
            self.log_dir, "flow_%s_%s.log" % (_safe_name(flow_id), role))

    def start(self, flow_id, src, dst, rate_mbps, duration_s):
        """执行完整启动流程；失败时回滚已下发的流表与端口。"""
        src, dst = str(src), str(dst)
        if src == dst:
            raise EngineError("same_endpoint", "源和目的不能是同一台主机", 400)
        if src not in self.hosts or dst not in self.hosts:
            raise EngineError("unknown_host", "未知主机：%s/%s" % (src, dst), 404)
        rate = float(rate_mbps)
        duration = float(duration_s)
        if not math.isfinite(rate) or rate <= 0:
            raise EngineError("invalid_rate", "rate_mbps 必须 > 0", 400)
        if not math.isfinite(duration) or duration <= 0:
            raise EngineError("invalid_duration", "duration_s 必须 > 0", 400)
        if duration > config.MAX_FLOW_DURATION_S:
            raise EngineError(
                "invalid_duration",
                "duration_s 不能超过 %g（OpenFlow hard_timeout 为 uint16）"
                % config.MAX_FLOW_DURATION_S, 400)
        dst_ip = _host_ip(self.hosts[dst])

        port = self.port_pool.acquire()
        route = None
        route_installed = False
        try:
            route = None
            last_error = None
            for attempt in range(max(1, config.ROUTE_RETRY_ATTEMPTS)):
                try:
                    route = self.route_client.route(
                        flow_id, src, dst, rate, duration, udp_dst=port)
                    break
                except RouteClientError as exc:
                    last_error = exc
                    if (exc.status != 503
                            or attempt + 1 >= config.ROUTE_RETRY_ATTEMPTS):
                        raise
                    self.logger.warning(
                        "流 %s 路由暂时不可用（%s），%.1fs 后重试 %d/%d",
                        flow_id, exc.code, config.ROUTE_RETRY_DELAY_S,
                        attempt + 1, config.ROUTE_RETRY_ATTEMPTS)
                    self.sleeper(config.ROUTE_RETRY_DELAY_S)
            if route is None:
                raise last_error or RouteClientError(
                    "route_failed", "路由重试耗尽", 503)
            route_installed = True
            returned_port = route.get("udp_dst")
            if returned_port is not None and int(returned_port) != port:
                # 控制器没有采纳候选端口时，以控制器为准，避免 iperf 发错端口。
                self.port_pool.release(port)
                port = self.port_pool.claim(int(returned_port))
            self.logger.info(
                "[Traffic] Flow %s->%s (%gMbps) routed via [%s] "
                "path: %s, Time: %.1fms",
                src, dst, rate,
                str(route.get("strategy", "?")).upper(),
                "->".join(str(node) for node in route.get("switch_path", [])),
                float(route.get("compute_ms", 0.0)))
            record = self._start_processes(
                flow_id, src, dst, dst_ip, port, rate, duration, route)
        except Exception:
            if route_installed:
                self._delete_route(flow_id, quiet=True)
            self.port_pool.release(port)
            raise
        return record

    def _start_processes(self, flow_id, src, dst, dst_ip, port, rate,
                         duration, route):
        server_log = open(self._log_path(flow_id, "server"), "ab", buffering=0)
        server = None
        client = None
        try:
            server_cmd = [self.iperf_bin, "-s", "-u", "-p", str(port)]
            server = self.hosts[dst].popen(
                server_cmd, stdout=server_log, stderr=subprocess.STDOUT)
            self.process_manager.register(
                flow_id, "server", server, server_log)
            if self.startup_grace_s > 0:
                self.sleeper(self.startup_grace_s)

            client_log = open(
                self._log_path(flow_id, "client"), "ab", buffering=0)
            iperf_seconds = max(1, int(math.ceil(duration)))
            client_cmd = [
                self.iperf_bin, "-c", dst_ip, "-u",
                "-b", "%gM" % rate, "-t", str(iperf_seconds),
                "-p", str(port),
            ]
            try:
                client = self.hosts[src].popen(
                    client_cmd, stdout=client_log, stderr=subprocess.STDOUT)
            except Exception:
                client_log.close()
                raise
            self.process_manager.register(flow_id, "client", client, client_log)
        except Exception:
            # 任一步失败：回收已起的进程，避免半条流遗留。
            self.process_manager.stop_flow(flow_id)
            self._close(server_log)
            raise

        started = self.clock()
        return {
            "flow_id": flow_id,
            "src": src,
            "dst": dst,
            "dst_ip": dst_ip,
            "udp_dst": port,
            "rate_mbps": rate,
            "duration_s": duration,
            "iperf_seconds": max(1, int(math.ceil(duration))),
            "deadline": started + duration,
            "started_monotonic": started,
            "started_at": time.time(),
            "strategy": route.get("strategy"),
            "switch_path": list(route.get("switch_path") or []),
            "path": list(route.get("path") or []),
            "compute_ms": float(route.get("compute_ms", 0.0)),
            "hops": route.get("hops"),
            "overcommit": bool(route.get("overcommit", False)),
            "cookie": route.get("cookie"),
            "client": client,
            "server": server,
        }

    def stop(self, record, reason="stopped"):
        """停止一条流并删除控制器侧规则；返回清理摘要。"""
        flow_id = record["flow_id"]
        processes = self.process_manager.stop_flow(flow_id)
        deleted = self._delete_route(flow_id)
        self.port_pool.release(record.get("udp_dst"))
        elapsed = max(0.0, self.clock() - record["started_monotonic"])
        self.logger.info(
            "[Traffic] Flow %s->%s finished after %.1fs "
            "(reason=%s, processes=%d, delete=%s)",
            record["src"], record["dst"], elapsed, reason,
            processes, deleted)
        return {
            "flow_id": flow_id,
            "reason": reason,
            "processes": processes,
            "deleted": bool(deleted),
            "elapsed_s": elapsed,
        }

    def _delete_route(self, flow_id, quiet=False):
        try:
            return self.route_client.delete(flow_id)
        except RouteClientError as exc:
            if not quiet:
                self.logger.warning(
                    "删除流 %s 失败（%s）：%s", flow_id, exc.code, exc.message)
            return False
        except Exception as exc:                             # noqa: BLE001
            if not quiet:
                self.logger.warning("删除流 %s 异常：%s", flow_id, exc)
            return False

    @staticmethod
    def _close(handle):
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass


# --------------------------------------------------------------------------
# 引擎
# --------------------------------------------------------------------------
class TrafficEngine(object):
    """到达调度 + 活跃流表 + 状态查询；控制端通过 HTTP 调用。"""

    def __init__(self, hosts, route_client=None, logger=None, clock=None,
                 sleeper=None, log_dir=None, process_manager=None):
        self.hosts = dict(hosts or {})
        self.logger = logger or logging.getLogger("p3.traffic.engine")
        self.clock = clock or time.monotonic
        self.sleeper = sleeper or time.sleep
        self.route_client = route_client or HttpRouteClient(logger=self.logger)
        self.process_manager = process_manager or ProcessManager(
            logger=self.logger)
        self.lifecycle = None
        self._lock = threading.RLock()
        self._running = False
        self._stopping = False
        self._stop_event = threading.Event()
        self._arrival_thread = None
        self._monitor_thread = None
        self._config = None
        self._trace = None
        self._trace_done = False
        self._active = {}
        self._flows_started = 0
        self._flows_finished = 0
        self._skipped = 0
        self._errors = deque(maxlen=_ERROR_LIMIT)
        self._flow_counter = 0
        self._starting = 0
        self._started_at = None
        self._port_pool = None
        self._readiness = None
        self.log_dir = log_dir or config.LOGS_DIR

    def set_readiness(self, callback):
        """注册 (ok, reason) 回调；agent 用它阻止不安全拓扑启动流量。"""
        self._readiness = callback

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def prepare(self, options=None):
        """校验参数并准备状态，但**不启动线程**（单测可直接驱动 lifecycle）。"""
        options = {} if options is None else dict(options)
        unknown = sorted(set(options) - _KNOWN_OPTIONS)
        if unknown:
            raise EngineError("invalid_parameter",
                              "未知参数：%s" % ", ".join(unknown), 400)
        if not self.hosts:
            raise EngineError("no_hosts",
                              "引擎没有注入真实主机，无法启动流量", 400)
        if self._readiness is not None:
            try:
                ready, reason = self._readiness()
            except Exception as exc:
                ready, reason = False, "P3 就绪检查失败：%s" % exc
            if not ready:
                raise EngineError(
                    "p3_not_ready",
                    reason or "当前拓扑未通过 P3 压测校验", 409)

        cfg = self._build_config(options)
        trace = self._load_trace(cfg.get("trace")) if cfg.get("trace") else None

        with self._lock:
            if self._stopping:
                raise EngineError("engine_stopping",
                                  "流量引擎正在清理上一轮，请稍后再 start", 409)
            if self._running:
                raise EngineError("engine_already_running",
                                  "流量引擎已在运行；先 POST /stop", 409)
            self._config = cfg
            self._trace = trace
            self._trace_done = False
            self._running = True
            self._stop_event = threading.Event()
            self._active = {}
            self._flows_started = 0
            self._flows_finished = 0
            self._skipped = 0
            self._errors.clear()
            self._flow_counter = 0
            self._starting = 0
            self._started_at = time.time()
            self._rng = random.Random(cfg["seed"])
            self._port_pool = UdpPortPool()
            self.lifecycle = FlowLifecycle(
                self.hosts, self.route_client, self.process_manager,
                self._port_pool, logger=self.logger, clock=self.clock,
                sleeper=self.sleeper, log_dir=self.log_dir,
                iperf_bin=cfg["iperf_bin"],
                startup_grace_s=cfg["startup_grace_s"])
            self._arrival_thread = threading.Thread(
                target=self._arrival_loop, name="p3-traffic-arrival",
                daemon=True)
            self._monitor_thread = threading.Thread(
                target=self._monitor_loop, name="p3-traffic-monitor",
                daemon=True)

        self.logger.info(
            "流量引擎启动：profile=%s seed=%s 平均间隔=%.2fs 平均时长=%.2fs "
            "速率=%sMbps 并发上限=%d trace=%s",
            cfg["profile"], cfg["seed"], cfg["mean_interarrival_s"],
            cfg["mean_duration_s"], cfg["flow_rate_mbps"],
            cfg["max_concurrent_flows"], "yes" if trace else "no")
        return cfg, trace

    def start(self, options=None):
        cfg, trace = self.prepare(options)
        self._arrival_thread.start()
        self._monitor_thread.start()
        return {"started": True, "config": cfg,
                "trace_flows": 0 if trace is None else len(trace)}

    def stop(self):
        with self._lock:
            if self._stopping:
                return {
                    "stopped_flows": 0,
                    "killed": 0,
                    "was_running": False,
                    "active_flows": len(self._active),
                    "already_stopping": True,
                }
            self._stopping = True
            was_running = self._running
            self._running = False
            self._stop_event.set()
            arrival = self._arrival_thread
            monitor = self._monitor_thread
        try:
            if arrival is not None and arrival.is_alive():
                arrival.join(timeout=5.0)
            with self._lock:
                active_ids = list(self._active)
            # 先对所有 iperf 并发发 TERM，避免逐条 wait 叠加导致清理超时；
            # 随后逐条 DELETE 流表、释放端口。
            processes = self.process_manager.stop_flows(active_ids)
            stopped = 0
            for flow_id in active_ids:
                summary = self._finish(flow_id, "engine_stop")
                if summary is not None:
                    stopped += 1
                    processes += summary["processes"]
            if monitor is not None and monitor.is_alive():
                monitor.join(timeout=2.0)
            # 兜底：注册表里若还有 monitor 未覆盖的进程，一并清掉。
            processes += self.process_manager.stop_all("engine_stop")
            if was_running:
                self.logger.info("流量引擎停止：清理 %d 条流 / %d 个进程",
                                 stopped, processes)
            return {
                "stopped_flows": stopped,
                "killed": processes,
                "was_running": was_running,
                "active_flows": len(self._active),
            }
        finally:
            with self._lock:
                self._stopping = False

    # ------------------------------------------------------------------
    # 拓扑重建后换主机
    # ------------------------------------------------------------------
    def replace_hosts(self, hosts):
        """在 engine 空闲时替换 host adapter（Mininet 重建后必须调用）。

        active / starting / running 任一非空都拒绝，避免旧 net 的进程
        仍在新 host 对象上操作。下一次 prepare() 会用新 hosts 重建
        FlowLifecycle。
        """
        with self._lock:
            if self._running or self._stopping or self._active or self._starting:
                raise EngineError(
                    "engine_busy",
                    "引擎仍有运行中的流量，不能替换主机表", 409)
            self.hosts = dict(hosts or {})
            return {"ok": True, "hosts": sorted(self.hosts)}

    # ------------------------------------------------------------------
    # 对外状态
    # ------------------------------------------------------------------
    def status(self):
        with self._lock:
            flows = [{
                "flow_id": rec["flow_id"],
                "src": rec["src"],
                "dst": rec["dst"],
                "udp_dst": rec["udp_dst"],
                "rate_mbps": rec["rate_mbps"],
                "duration_s": rec["duration_s"],
                "deadline_in_s": max(0.0, rec["deadline"] - self.clock()),
                "strategy": rec["strategy"],
                "switch_path": rec["switch_path"],
                "hops": rec.get("hops"),
                "compute_ms": rec.get("compute_ms"),
                "overcommit": rec.get("overcommit", False),
                "cookie": rec.get("cookie"),
            } for rec in self._active.values()]
            return {
                "ok": True,
                "running": self._running,
                "stopping": self._stopping,
                "active_flows": len(self._active),
                "skipped": self._skipped,
                "started_at": self._started_at,
                "config": self._config,
                "errors": list(self._errors),
                "flows": flows,
                "totals": {
                    "started": self._flows_started,
                    "finished": self._flows_finished,
                    "skipped": self._skipped,
                },
                "trace_flows": 0 if self._trace is None else len(self._trace),
                "trace_done": self._trace_done,
                "ports_in_use": (0 if self._port_pool is None
                                 else self._port_pool.in_use),
            }

    # ------------------------------------------------------------------
    # 到达线程
    # ------------------------------------------------------------------
    def _arrival_loop(self):
        try:
            if self._trace is not None:
                self._replay_trace()
            else:
                self._random_arrivals()
        except Exception as exc:                             # noqa: BLE001
            self._record_error("到达线程异常：%s" % exc)
            self.logger.exception("到达线程异常")

    def _random_arrivals(self):
        cfg = self._config
        while not self._stop_event.is_set():
            interval = sample_interarrival(
                self._rng, cfg["mean_interarrival_s"])
            if self._stop_event.wait(interval):
                return
            src, dst = choose_hosts(self._rng, self.hosts)
            rate = sample_rate(self._rng, cfg["flow_rate_mbps"])
            duration = sample_duration(self._rng, cfg["mean_duration_s"])
            self.launch_flow(src, dst, rate, duration)

    def _replay_trace(self):
        started = self.clock()
        # 同一 t 的流并行启动；否则 32 条 burst 会被 0.2s 的串行启动
        # 拖成十几秒，失去“同时到达”的意义。
        groups = []
        for item in self._trace:
            if groups and abs(float(item["t"]) - groups[-1][0]) < 1e-9:
                groups[-1][1].append(item)
            else:
                groups.append((float(item["t"]), [item]))
        for when, group in groups:
            delay = when - (self.clock() - started)
            if delay > 0 and self._stop_event.wait(delay):
                return
            if self._stop_event.is_set():
                return
            workers = min(config.TRACE_LAUNCH_WORKERS, len(group))
            if workers <= 1:
                for item in group:
                    self.launch_flow(
                        item["src"], item["dst"], item["rate_mbps"],
                        item["duration_s"], flow_id=item.get("id"))
            else:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = [
                        pool.submit(
                            self.launch_flow, item["src"], item["dst"],
                            item["rate_mbps"], item["duration_s"],
                            item.get("id"))
                        for item in group
                    ]
                    for future in futures:
                        future.result()
        self._trace_done = True
        self.logger.info("trace 回放完成：%d 条流已按时间表启动", len(self._trace))

    # ------------------------------------------------------------------
    # 单流调度
    # ------------------------------------------------------------------
    def launch_flow(self, src, dst, rate_mbps, duration_s, flow_id=None):
        """启动一条流；并发上限/路由失败时返回 ``None`` 并记录原因。"""
        with self._lock:
            if (len(self._active) + self._starting
                    >= self._config["max_concurrent_flows"]):
                self._skipped += 1
                self.logger.info(
                    "达到并发上限 %d，跳过本次到达（skipped=%d）",
                    self._config["max_concurrent_flows"], self._skipped)
                return None
            self._starting += 1
            if flow_id is None:
                flow_id = self._next_flow_id()
            else:
                flow_id = str(flow_id)
                if not FLOW_ID_RE.match(flow_id):
                    self._starting = max(0, self._starting - 1)
                    self._record_error("非法 flow_id：%r" % flow_id)
                    return None
                if flow_id in self._active:
                    self._starting = max(0, self._starting - 1)
                    self._record_error("flow_id 重复：%s" % flow_id)
                    return None
        try:
            record = self.lifecycle.start(
                flow_id, src, dst, rate_mbps, duration_s)
        except (EngineError, RouteClientError) as exc:
            with self._lock:
                self._starting = max(0, self._starting - 1)
            self._record_error("流 %s 启动失败：%s" % (flow_id, exc.message))
            self.logger.warning("流 %s 启动失败：%s", flow_id, exc.message)
            return None
        except Exception as exc:                             # noqa: BLE001
            with self._lock:
                self._starting = max(0, self._starting - 1)
            self._record_error("流 %s 启动异常：%s" % (flow_id, exc))
            self.logger.exception("流 %s 启动异常", flow_id)
            return None
        with self._lock:
            self._active[flow_id] = record
            self._flows_started += 1
            self._starting = max(0, self._starting - 1)
        return {
            "flow_id": flow_id,
            "src": record["src"],
            "dst": record["dst"],
            "udp_dst": record["udp_dst"],
            "rate_mbps": record["rate_mbps"],
            "duration_s": record["duration_s"],
            "switch_path": record["switch_path"],
        }

    def _next_flow_id(self):
        for _ in range(0x10000):
            self._flow_counter += 1
            candidate = "f%05d" % self._flow_counter
            if candidate not in self._active:
                return candidate
        raise EngineError("flow_id_exhausted", "flow_id 已耗尽", 503)

    # ------------------------------------------------------------------
    # 监控线程 / 清理
    # ------------------------------------------------------------------
    def _monitor_loop(self):
        while not self._stop_event.wait(config.IPERF_POLL_INTERVAL_S):
            try:
                self.check_flows()
                self.process_manager.poll_all()
            except Exception as exc:                         # noqa: BLE001
                self._record_error("监控线程异常：%s" % exc)
                self.logger.exception("监控线程异常")

    def check_flows(self, now=None):
        """到期或进程提前退出 → 启动清理；返回本轮清理的 flow_id 列表。"""
        now = self.clock() if now is None else now
        with self._lock:
            snapshot = list(self._active.items())
        cleaned = []
        for flow_id, record in snapshot:
            reason = None
            if now >= record["deadline"]:
                reason = "duration_elapsed"
            else:
                try:
                    if record["client"].poll() is not None:
                        reason = "client_exited"
                    elif record["server"].poll() is not None:
                        reason = "server_exited"
                except Exception:                            # noqa: BLE001
                    reason = "poll_failed"
            if reason is not None and self._finish(flow_id, reason):
                cleaned.append(flow_id)
        return cleaned

    def _finish(self, flow_id, reason):
        with self._lock:
            record = self._active.pop(flow_id, None)
        if record is None:
            return None
        try:
            summary = self.lifecycle.stop(record, reason)
        except Exception as exc:                             # noqa: BLE001
            summary = {"flow_id": flow_id, "reason": reason,
                       "processes": 0, "deleted": False, "elapsed_s": 0.0}
            self._record_error("清理流 %s 失败：%s" % (flow_id, exc))
            self.logger.exception("清理流 %s 失败", flow_id)
        with self._lock:
            self._flows_finished += 1
        return summary

    # ------------------------------------------------------------------
    # 参数 / trace
    # ------------------------------------------------------------------
    def _build_config(self, options):
        profile_name = options.get("profile") or config.DEFAULT_PROFILE
        try:
            profile = config.get_profile(profile_name)
        except KeyError:
            raise EngineError(
                "unknown_profile",
                "未知 profile %r，可选：%s"
                % (profile_name, ", ".join(config.PROFILE_NAMES)), 400)

        cfg = {
            "profile": profile["name"],
            "link_capacity_mbps": profile["link_capacity_mbps"],
            "flow_rate_mbps": list(profile["flow_rate_mbps"]),
            "mean_duration_s": float(profile["mean_duration_s"]),
            "mean_interarrival_s": float(profile["mean_interarrival_s"]),
            "max_concurrent_flows": int(profile["max_concurrent_flows"]),
            "seed": int(options.get("seed", config.SEED)),
            "trace": options.get("trace"),
            "scenario": options.get("scenario"),
            "iperf_bin": config.IPERF_BIN,
            "startup_grace_s": float(options.get(
                "startup_grace_s", config.IPERF_STARTUP_GRACE_S)),
        }

        for key in ("mean_duration_s", "mean_interarrival_s",
                    "startup_grace_s"):
            if key not in options or options[key] is None:
                continue
            value = self._number(options[key], key)
            if value <= 0 and key != "startup_grace_s":
                raise EngineError("invalid_parameter", "%s 必须 > 0" % key, 400)
            if value < 0:
                raise EngineError("invalid_parameter", "%s 必须 >= 0" % key,
                                  400)
            cfg[key] = value

        if options.get("flow_rate_mbps") is not None:
            bounds = options["flow_rate_mbps"]
            if (not isinstance(bounds, (list, tuple)) or len(bounds) != 2):
                raise EngineError(
                    "invalid_parameter",
                    "flow_rate_mbps 必须是 [min, max]", 400)
            low = self._number(bounds[0], "flow_rate_mbps[0]")
            high = self._number(bounds[1], "flow_rate_mbps[1]")
            if not (0 < low <= high):
                raise EngineError(
                    "invalid_parameter",
                    "flow_rate_mbps 必须满足 0 < min <= max", 400)
            cfg["flow_rate_mbps"] = [low, high]

        if options.get("max_concurrent_flows") is not None:
            value = options["max_concurrent_flows"]
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise EngineError(
                    "invalid_parameter",
                    "max_concurrent_flows 必须是正整数", 400)
            cfg["max_concurrent_flows"] = value

        if options.get("seed") is not None:
            value = options["seed"]
            if isinstance(value, bool) or not isinstance(value, int):
                raise EngineError("invalid_parameter", "seed 必须是整数", 400)
            cfg["seed"] = value

        return cfg

    @staticmethod
    def _number(value, name):
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise EngineError("invalid_parameter", "%s 必须是数字" % name, 400)
        if not math.isfinite(number):
            raise EngineError("invalid_parameter", "%s 必须是有限数" % name, 400)
        return number

    def _load_trace(self, value):
        if isinstance(value, dict):
            data = value
        elif isinstance(value, str):
            path = value if os.path.isabs(value) else os.path.join(
                config.PROJECT_ROOT, value)
            if not os.path.isfile(path):
                raise EngineError("trace_not_found",
                                  "trace 文件不存在：%s" % path, 400)
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
            except (OSError, ValueError) as exc:
                raise EngineError("invalid_trace",
                                  "trace 读取失败：%s" % exc, 400)
        else:
            raise EngineError("invalid_trace",
                              "trace 必须是文件路径或对象", 400)

        flows = data.get("flows") if isinstance(data, dict) else None
        if not isinstance(flows, list):
            raise EngineError("invalid_trace", "trace.flows 必须是数组", 400)
        parsed = []
        seen_ids = set()
        last_t = 0.0
        for index, item in enumerate(flows):
            if not isinstance(item, dict):
                raise EngineError(
                    "invalid_trace", "trace.flows[%d] 不是对象" % index, 400)
            src, dst = item.get("src"), item.get("dst")
            if not src or not dst or str(src) == str(dst):
                raise EngineError(
                    "invalid_trace",
                    "trace.flows[%d] 的 src/dst 非法" % index, 400)
            if str(src) not in self.hosts or str(dst) not in self.hosts:
                raise EngineError(
                    "invalid_trace",
                    "trace.flows[%d] 引用了未知主机" % index, 400)
            t = self._number(item.get("t", 0.0), "trace.t")
            rate = self._number(item.get("rate_mbps"), "trace.rate_mbps")
            duration = self._number(item.get("duration_s"),
                                    "trace.duration_s")
            if t < 0 or t < last_t:
                raise EngineError(
                    "invalid_trace",
                    "trace.flows[%d] 的 t 必须非负且递增" % index, 400)
            if rate <= 0 or duration <= 0:
                raise EngineError(
                    "invalid_trace",
                    "trace.flows[%d] 的 rate/duration 必须 > 0" % index, 400)
            if duration > config.MAX_FLOW_DURATION_S:
                raise EngineError(
                    "invalid_trace",
                    "trace.flows[%d] 的 duration_s 不能超过 %g"
                    "（OpenFlow hard_timeout 为 uint16）"
                    % (index, config.MAX_FLOW_DURATION_S), 400)
            last_t = t
            flow_id = item.get("id")
            if flow_id is not None:
                flow_id = str(flow_id)
                if not FLOW_ID_RE.match(flow_id):
                    raise EngineError(
                        "invalid_trace",
                        "trace.flows[%d] 的 id 非法" % index, 400)
                if flow_id in seen_ids:
                    raise EngineError(
                        "invalid_trace", "trace 中 flow id 重复：%s" % flow_id,
                        400)
                seen_ids.add(flow_id)
            parsed.append({
                "t": t,
                "src": str(src),
                "dst": str(dst),
                "rate_mbps": rate,
                "duration_s": duration,
                "id": flow_id,
            })
        return parsed

    # ------------------------------------------------------------------
    # 错误记录
    # ------------------------------------------------------------------
    def _record_error(self, message):
        with self._lock:
            self._errors.append({
                "ts": time.time(),
                "message": str(message),
            })
