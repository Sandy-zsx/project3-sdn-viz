#!/usr/bin/env python3
"""Mininet 控制代理：把「在主机里执行 ping」变成一个本地 HTTP 接口。

为什么不是一个独立的进程去跑 `mnexec`：
  * 只有启动 Mininet 的进程手里有 net.hosts 和各主机的 PID；
  * 在 Mininet 之外重新找 PID 既脆又容易杀错进程；
  * 用 Mininet 自己的 node.popen() 执行命令，天然带 mnexec 命名空间，
    也不需要经过 shell，主机名先按 net.hosts 白名单校验，避免注入。

这个代理只监听回环地址，供 serve.py 的 /api/* 转发使用：

    GET    /health          就绪状态、主机数、活跃任务数
    GET    /hosts           [{name, ip, mac}]
    POST   /ping            {src,dst,count?,timeout?,size?,interval?} → 单次 ping 汇总
    POST   /ping/start      {src,dst,size?,interval?} → {job_id}
    GET    /ping/{job_id}   运行状态（running/elapsed/sent/received/loss/rtt）
    DELETE /ping/{job_id}   停止持续 ping
    GET    /ping            当前所有任务
    POST   /pingall         {count?,size?,interval?,duration?,parallel?}
                            → 所有主机两两 ping 的后台任务；duration 秒内循环跑，
                              parallel 对同时进行（终端 pingall 一次只跑一对，
                              拓扑上会「逐条亮」，这里让多条链路同时亮）
    GET    /pingall/{id}    进度与逐对结果
    DELETE /pingall/{id}    停止 PingAll
    POST   /udp/start       {src,dst,count?,size?,interval?} → 单向 UDP 发送任务
    GET    /udp/{id}        已发/总数
    DELETE /udp/{id}        停止 UDP 任务

v1.4 新增（拓扑重建，要求 --no-cli）：

    GET    /spec                    当前生效的规范化 spec
    POST   /topology/apply          {spec:{...}} → 202 {job_id}
    GET    /topology/apply/{id}     重建状态机 / 日志 / 结果 spec
    POST   /topology/reset          重新应用启动时的基线 spec

启动（需要 root，因为 Mininet 要建命名空间和 veth）。两种方式：

    # 1) spec 驱动（推荐，支持在线重建）
    sudo python3 mininet_agent.py --spec topology_specs/grid20.json --no-cli

    # 2) 旧的自定义拓扑模块（只读，不支持在线重建）
    sudo python3 mininet_agent.py \
        --custom /home/lab/project2/topo_20nodes.py --topo grid20

它会用 RemoteController 连接 127.0.0.1:6633 上的 Ryu，然后进入 Mininet CLI
（--no-cli 时不进入）。Ryu 先起后起都行，OVS 会自动重连。

依赖：mininet（系统包）、ping（iputils）。只用标准库实现 HTTP 服务。
"""

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# root 进程直接 import 同目录的 spec 校验模块；脚本目录已在 sys.path[0]
from topology_spec import SpecError, normalize_spec, topology_signature

AGENT_VERSION = "1.6"
MAX_BODY = 512 * 1024
MAX_JOBS = 16
MAX_PINGALL_JOBS = 4
MAX_UDP_JOBS = 8
JOB_RETENTION = 600.0   # 秒，已结束的任务保留这么久，方便前端补拿最后一次状态
JOB_IDLE_TIMEOUT = 90.0  # 秒；页面关了没人轮询，别让持续 ping 永久跑下去

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
RUN_DIR = os.path.join(ROOT_DIR, "run")
LAST_GOOD_SPEC = os.path.join(RUN_DIR, "last-good-topology.json")
CURRENT_SPEC = os.path.join(RUN_DIR, "current-topology.json")
RYU_WAIT_SECONDS = 20.0   # 重建后等 Ryu 发现全部 DPID 的上界
P3_READY_SECONDS = 30.0   # P3 topology.ready + default flows 的上界
P3_DEFAULT_FLOWS_PER_SWITCH = 4   # 首版 h1..h4，每交换机 4 条默认目的流
P3_REQUIRED_HOST_MACS = {
    "h1": "00:00:00:00:00:01",
    "h4": "00:00:00:00:00:04",
}
MAX_REBUILD_JOBS = 16

# 单向 UDP：发送端只发不等回包；目的端起一个临时接收 socket，
# 避免内核回 ICMP port-unreachable，把“单向”变成有回程流量。
UDP_RECEIVER = r"""
import socket, sys, time
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("0.0.0.0", int(sys.argv[1])))
s.settimeout(0.4)
end = time.time() + float(sys.argv[2])
while time.time() < end:
    try:
        s.recvfrom(65535)
    except Exception:
        pass
"""
UDP_SENDER = r"""
import socket, sys, time
ip, port, count, size, interval = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), float(sys.argv[5])
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
payload = b"x" * max(1, size)
for i in range(count):
    s.sendto(payload, (ip, port))
    print(i + 1, flush=True)
    if i + 1 < count:
        time.sleep(interval)
"""

# ping 输出的解析。强制 LC_ALL=C 之后格式是稳定的：
#   64 bytes from 10.0.0.4: icmp_seq=1 ttl=64 time=0.054 ms
#   4 packets transmitted, 4 received, 0% packet loss, time 3004ms
#   rtt min/avg/max/mdev = 0.041/0.052/0.063/0.011 ms
RE_REPLY = re.compile(r"icmp_seq=(\d+).*?time[=<]([\d.]+)\s*ms")
RE_TIMEOUT = re.compile(r"no answer yet for icmp_seq=(\d+)")
RE_SUMMARY = re.compile(
    r"(\d+)\s+packets transmitted,\s*(\d+)\s+(?:packets\s+)?received"
)
RE_RTT = re.compile(
    r"rtt min/avg/max/mdev = ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+)\s*ms"
)


class ApiError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def now():
    return time.monotonic()


def _float_or_none(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_ping_output(out):
    """从一次 ping 的完整输出里取汇总值；解析失败时返回 None 字段。"""
    sent = received = None
    rtt_min = rtt_avg = rtt_max = None
    for line in (out or "").splitlines():
        m = RE_SUMMARY.search(line)
        if m:
            sent, received = int(m.group(1)), int(m.group(2))
        m = RE_RTT.search(line)
        if m:
            rtt_min = _float_or_none(m.group(1))
            rtt_avg = _float_or_none(m.group(2))
            rtt_max = _float_or_none(m.group(3))
    loss = None
    if sent:
        loss = round((sent - received) * 100.0 / sent, 2)
    return {
        "sent": sent,
        "received": received,
        "loss": loss,
        "rtt_min_ms": rtt_min,
        "rtt_avg_ms": rtt_avg,
        "rtt_max_ms": rtt_max,
    }


class PingJob:
    """一个持续 ping 任务，后台线程读输出，主线程只查状态。"""

    def __init__(self, src, dst, proc, cmd):
        self.id = uuid.uuid4().hex[:8]
        self.src = src.name
        self.dst = dst.name
        self.dst_ip = dst.IP()
        self.cmd = cmd
        self.proc = proc
        self.started = now()
        self.finished = None
        self.running = True
        self.sent = 0
        self.received = 0
        self.loss = None
        self.rtt_min = None
        self.rtt_avg = None
        self.rtt_max = None
        self.rtt_mdev = None
        self._rtt_sum = 0.0
        self._rtt_count = 0
        self.last_line = ""
        self.lines = deque(maxlen=40)
        self.error = None
        self.last_poll = now()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def _reader(self):
        try:
            for raw in iter(self.proc.stdout.readline, ""):
                if not raw:
                    break
                line = raw.rstrip()
                if not line:
                    continue
                with self._lock:
                    self.lines.append(line)
                    self.last_line = line
                    m = RE_REPLY.search(line)
                    if m:
                        seq = int(m.group(1))
                        self.sent = max(self.sent, seq)
                        self.received += 1
                        rtt = _float_or_none(m.group(2))
                        if rtt is not None:
                            self.rtt_min = rtt if self.rtt_min is None else min(self.rtt_min, rtt)
                            self.rtt_max = rtt if self.rtt_max is None else max(self.rtt_max, rtt)
                            self._rtt_sum += rtt
                            self._rtt_count += 1
                            self.rtt_avg = self._rtt_sum / self._rtt_count
                    else:
                        m = RE_TIMEOUT.search(line)
                        if m:
                            self.sent = max(self.sent, int(m.group(1)))
                        m = RE_SUMMARY.search(line)
                        if m:
                            self.sent = int(m.group(1))
                            self.received = int(m.group(2))
                        m = RE_RTT.search(line)
                        if m:
                            self.rtt_min = _float_or_none(m.group(1))
                            self.rtt_avg = _float_or_none(m.group(2))
                            self.rtt_max = _float_or_none(m.group(3))
                            self.rtt_mdev = _float_or_none(m.group(4))
        except Exception as e:  # 读线程不能把整个代理带崩
            with self._lock:
                self.error = str(e)
        finally:
            try:
                self.proc.wait(timeout=1.0)
            except Exception:
                pass
            with self._lock:
                self.running = False
                self.finished = now()
                self.loss = self._loss_locked()
                if self.rtt_avg is None and self.rtt_min is not None:
                    # 只有零星回包时没有 summary 行，至少给个可用的均值
                    self.rtt_avg = self.rtt_min

    def _loss_locked(self):
        if self.sent <= 0:
            return None
        return round((self.sent - self.received) * 100.0 / self.sent, 2)

    def snapshot(self):
        with self._lock:
            elapsed = (self.finished or now()) - self.started
            return {
                "job_id": self.id,
                "src": self.src,
                "dst": self.dst,
                "dst_ip": self.dst_ip,
                "command": " ".join(self.cmd),
                "running": self.running,
                "elapsed_s": round(elapsed, 1),
                "sent": self.sent,
                "received": self.received,
                "loss": self.loss if not self.running else self._loss_locked(),
                "rtt_min_ms": self.rtt_min,
                "rtt_avg_ms": self.rtt_avg,
                "rtt_max_ms": self.rtt_max,
                "last_line": self.last_line,
                "error": self.error,
            }

    def stop(self, wait=3.0):
        if self.proc.poll() is None:
            try:
                self.proc.terminate()
            except ProcessLookupError:
                pass
            try:
                self.proc.wait(timeout=wait)
            except subprocess.TimeoutExpired:
                try:
                    self.proc.kill()
                except ProcessLookupError:
                    pass
        self._thread.join(timeout=wait)
        with self._lock:
            if self.running:
                self.running = False
                self.finished = now()
                self.loss = self._loss_locked()
        return self.snapshot()


class PingAllJob:
    """后台两两 ping 所有主机；前端轮询进度，不必一次 HTTP 等完。

    与终端 `pingall` 的差别：终端一次只跑一对，拓扑上是「逐条亮」；这里用
    `parallel` 个工作线程同时跑多对，并在 `duration` 秒内循环跑完整轮，
    这样多条链路会同时亮、并持续到时长结束，而不是 4 个包打完就熄。
    """

    def __init__(self, agent, pairs, count, timeout, size, interval,
                 duration=10.0, parallel=4):
        self.id = uuid.uuid4().hex[:8]
        self.agent = agent
        self.pairs = pairs
        self.count = count
        self.timeout = timeout
        self.size = size
        self.interval = interval
        self.duration = duration
        self.parallel = max(1, min(parallel, len(pairs)))
        self.deadline = now() + duration
        self.started = now()
        self.finished = None
        self.running = True
        self.cancelled = False
        self.error = None
        self.runs = 0                 # 已执行的对次数（含循环轮次）
        self._next = 0                # 下一个要跑的 pair 下标；取模循环
        self._results = {}            # (src, dst) -> 最近一次结果
        self._active = {}             # (src, dst) -> True，正在跑的对
        self._procs = {}              # worker 下标 -> 子进程
        self._workers_left = self.parallel
        self._lock = threading.Lock()
        self._threads = [
            threading.Thread(target=self._worker, args=(w,), daemon=True)
            for w in range(self.parallel)
        ]
        for t in self._threads:
            t.start()

    def _worker(self, w):
        try:
            while True:
                with self._lock:
                    if self.cancelled or now() >= self.deadline:
                        break
                    src, dst = self.pairs[self._next % len(self.pairs)]
                    self._next += 1
                    key = (src.name, dst.name)
                    self._active[key] = True
                try:
                    self._run_pair(w, src, dst)
                finally:
                    with self._lock:
                        self._active.pop(key, None)
        except Exception as e:
            with self._lock:
                self.error = str(e)
        finally:
            with self._lock:
                self._workers_left -= 1
                if self._workers_left <= 0:
                    self.running = False
                    self.finished = now()

    def _run_pair(self, w, src, dst):
        cmd = self.agent._ping_cmd(
            dst.IP(), self.count, self.timeout, self.size, self.interval
        )
        proc = src.popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        with self._lock:
            self._procs[w] = proc
            cancelled = self.cancelled
        if cancelled:                      # 启动与停止撞车，别让它继续跑
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
        err = None
        try:
            out, _ = proc.communicate(
                timeout=self.count * ((self.interval or 0.2) + self.timeout + 0.3) + 6.0
            )
        except subprocess.TimeoutExpired:
            proc.kill()
            out, _ = proc.communicate()
            err = "超时"
        finally:
            with self._lock:
                self._procs.pop(w, None)
        parsed = parse_ping_output(out)
        result = {
            "src": src.name,
            "dst": dst.name,
            "dst_ip": dst.IP(),
            "command": " ".join(cmd),
            **parsed,
        }
        if parsed["sent"] is None and err is None:
            err = "没有可解析的 ping 结果"
        if err:
            result["error"] = err
        with self._lock:
            self._results[(src.name, dst.name)] = result
            self.runs += 1

    def snapshot(self):
        with self._lock:
            results = [self._results[k] for k in
                       ((s.name, d.name) for s, d in self.pairs)
                       if k in self._results]
            sent = sum((r.get("sent") or 0) for r in results)
            received = sum((r.get("received") or 0) for r in results)
            loss = round((sent - received) * 100.0 / sent, 2) if sent else None
            active = [{"src": s, "dst": d} for (s, d) in self._active]
            return {
                "job_id": self.id,
                "kind": "pingall",
                "total": len(self.pairs),
                "completed": len(results),
                "running": self.running,
                "cancelled": self.cancelled,
                "elapsed_s": round((self.finished or now()) - self.started, 1),
                "duration": self.duration,
                "parallel": self.parallel,
                "rounds": self.runs // len(self.pairs) if self.pairs else 0,
                "runs": self.runs,
                "sent": sent,
                "received": received,
                "loss": loss,
                "current": active[0] if active else None,
                "active": active,
                "results": results,
                "error": self.error,
            }

    def stop(self, wait=3.0):
        with self._lock:
            self.cancelled = True
            procs = list(self._procs.values())
        for proc in procs:
            if proc.poll() is None:
                try:
                    proc.terminate()
                except ProcessLookupError:
                    pass
        end = time.time() + wait
        for t in self._threads:
            # 总等待时间有上界；多个 worker 不叠加成 N×wait
            t.join(timeout=max(0.05, end - time.time()))
        with self._lock:
            self.running = False
            if self.finished is None:
                self.finished = now()
        return self.snapshot()


class UdpJob:
    """单向 UDP：目的端临时收包，源端只发不等回包。"""

    def __init__(self, src, dst, count, size, interval):
        self.id = uuid.uuid4().hex[:8]
        self.src = src.name
        self.dst = dst.name
        self.dst_ip = dst.IP()
        self.count = count
        self.size = size
        self.interval = interval
        # 目的端口取一个本次任务独占的临时端口
        self.port = 40000 + (int(self.id, 16) % 20000)
        self.started = now()
        self.finished = None
        self.running = True
        self.sent = 0
        self.error = None
        self._lock = threading.Lock()
        self.receiver = None
        self.proc = None
        duration = max(3.0, count * interval + 2.0)
        self.receiver_cmd = ["python3", "-u", "-c", UDP_RECEIVER,
                             str(self.port), str(duration)]
        self.cmd = ["python3", "-u", "-c", UDP_SENDER, self.dst_ip,
                    str(self.port), str(count), str(size), str(interval)]
        try:
            self.receiver = dst.popen(
                self.receiver_cmd,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True,
            )
            time.sleep(0.35)
            if self.receiver.poll() is not None:
                raise RuntimeError("UDP 接收端启动失败")
            self.proc = src.popen(
                self.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
            )
        except Exception:
            self._stop_receiver()
            self.running = False
            self.finished = now()
            raise
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def _reader(self):
        try:
            for raw in iter(self.proc.stdout.readline, ""):
                if not raw:
                    break
                line = raw.strip()
                if not line:
                    continue
                try:
                    n = int(line.split()[0])
                except (ValueError, IndexError):
                    continue
                with self._lock:
                    self.sent = max(self.sent, n)
        except Exception as e:
            with self._lock:
                self.error = str(e)
        finally:
            try:
                self.proc.wait(timeout=1.0)
            except Exception:
                pass
            self._stop_receiver()
            with self._lock:
                self.running = False
                self.finished = now()

    def _stop_receiver(self):
        proc = self.receiver
        self.receiver = None
        if proc is None:
            return
        if proc.poll() is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass

    def snapshot(self):
        with self._lock:
            elapsed = (self.finished or now()) - self.started
            return {
                "job_id": self.id,
                "kind": "udp",
                "src": self.src,
                "dst": self.dst,
                "dst_ip": self.dst_ip,
                "port": self.port,
                "count": self.count,
                "sent": self.sent,
                "size": self.size,
                "interval_s": self.interval,
                "running": self.running,
                "elapsed_s": round(elapsed, 1),
                "command": " ".join(self.cmd),
                "receiver_command": " ".join(self.receiver_cmd),
                "error": self.error,
            }

    def stop(self, wait=3.0):
        with self._lock:
            proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
        self._thread.join(timeout=wait)
        self._stop_receiver()
        with self._lock:
            self.running = False
            if self.finished is None:
                self.finished = now()
        return self.snapshot()


# ---------------------------------------------------------------- spec / 重建
def load_spec_file(path):
    """读入并规范化一份 spec；失败时抛 SpecError（带可读中文）。"""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except OSError as exc:
        raise SpecError("读取 spec 文件失败：%s" % exc)
    except ValueError as exc:
        raise SpecError("spec 不是合法 JSON：%s" % exc)
    return normalize_spec(raw)


def save_spec_file(path, spec):
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(spec, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(tmp, path)


def build_topology(spec):
    """把规范化 spec 转成 Mininet Topo。"""
    from mininet.link import TCLink
    from mininet.topo import Topo

    class SpecTopo(Topo):
        def build(self):
            for switch in spec["switches"]:
                self.addSwitch(
                    switch["name"], dpid=format(int(switch["dpid"]), "x")
                )
            for host in spec["hosts"]:
                kwargs = {"ip": host["ip"]}
                if host.get("mac"):
                    kwargs["mac"] = host["mac"]
                self.addHost(host["name"], **kwargs)
            for link in spec["links"]:
                self.addLink(
                    link["a"], link["b"], cls=TCLink,
                    port1=link["port_a"], port2=link["port_b"],
                    bw=link["bw"],
                    delay="%sms" % link["delay_ms"],
                    loss=link["loss"] * 100.0,
                )

    return SpecTopo()


def build_network(spec, controller_ip, controller_port):
    """按 spec 构建（但不启动）一个新的 Mininet 网络。"""
    from mininet.net import Mininet
    from mininet.node import OVSKernelSwitch, RemoteController

    net = Mininet(
        topo=build_topology(spec), controller=None,
        switch=OVSKernelSwitch, build=False,
    )
    net.addController(
        RemoteController("c0", ip=controller_ip, port=controller_port)
    )
    net.build()
    return net


def _intf_port(intf):
    """Mininet 的 Intf 上没有 .port；端口记在 node.ports[intf]。"""
    node = getattr(intf, "node", None)
    ports = getattr(node, "ports", None)
    if isinstance(ports, dict):
        return ports.get(intf)
    return getattr(intf, "port", None)


def refresh_ports_from_net(net, spec):
    """读回 Mininet 实际分配的端口，返回新的规范化 spec。

    正常情况下与 spec 一致；端口被内核/OVS 改写时以此为准，避免前端显示的
    端口和真实流表对不上。
    """
    links_by_pair = {}
    for link in net.links:
        try:
            a = link.intf1.node.name
            b = link.intf2.node.name
        except AttributeError:
            continue
        links_by_pair[tuple(sorted((a, b)))] = link
    changed = False
    for link in spec["links"]:
        actual = links_by_pair.get(tuple(sorted((link["a"], link["b"]))))
        if actual is None:
            continue
        if actual.intf1.node.name == link["a"]:
            port_a, port_b = _intf_port(actual.intf1), _intf_port(actual.intf2)
        else:
            port_a, port_b = _intf_port(actual.intf2), _intf_port(actual.intf1)
        if port_a and port_a != link["port_a"]:
            link["port_a"] = port_a
            changed = True
        if port_b and port_b != link["port_b"]:
            link["port_b"] = port_b
            changed = True
    if not changed:
        return spec
    try:
        return normalize_spec(spec)
    except SpecError:
        return spec


def http_get_json(url, timeout=2.0):
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    return json.loads(raw.decode("utf-8", "replace"))


class RebuildJob:
    """一次拓扑重建的状态机。日志保留最近 200 行，供前端轮询展示。"""

    def __init__(self, spec):
        self.id = uuid.uuid4().hex[:8]
        self.spec = spec
        self.status = "running"      # running | done | failed
        self.stage = "queued"
        self.message = ""
        self.error = None
        self.rolled_back = False
        self.result_spec = None
        self.p3_ready = False
        self.p3_reason = "重建尚未完成"
        self.logs = deque(maxlen=200)
        self.started = now()
        self.finished = None
        self._lock = threading.Lock()

    def log(self, message):
        with self._lock:
            self.logs.append(
                "[%s] %s" % (time.strftime("%H:%M:%S"), message)
            )
            self.message = message

    def set_stage(self, stage):
        with self._lock:
            self.stage = stage

    def finish(self, status, error=None, result_spec=None):
        with self._lock:
            self.status = status
            self.stage = status
            self.error = error
            if result_spec is not None:
                self.result_spec = result_spec
            self.finished = now()

    def snapshot(self):
        with self._lock:
            return {
                "job_id": self.id,
                "kind": "rebuild",
                "status": self.status,
                "stage": self.stage,
                "ok": self.status != "failed",
                "message": self.message,
                "error": self.error,
                "rolled_back": self.rolled_back,
                "p3_ready": bool(self.p3_ready),
                "p3_reason": self.p3_reason,
                "logs": list(self.logs),
                "elapsed_ms": int(
                    ((self.finished or now()) - self.started) * 1000
                ),
                "spec": self.result_spec,
                "summary": {
                    "n_switches": len(self.spec["switches"]),
                    "n_hosts": len(self.spec["hosts"]),
                    "n_links": len(self.spec["links"]),
                    "name": self.spec.get("name"),
                },
            }


class Agent:
    def __init__(self, net, spec=None, baseline_spec=None,
                 controller_ip="127.0.0.1", controller_port=6633,
                 ryu_rest=None, allow_rebuild=False,
                 p3_supported_hosts=None, p3_engine_port=8090):
        self.net = net
        self.spec = spec
        self.baseline_spec = baseline_spec or spec
        self.controller_ip = controller_ip
        self.controller_port = controller_port
        self.ryu_rest = (ryu_rest or "").rstrip("/")
        self.allow_rebuild = allow_rebuild
        self.rebuilding = False
        self._shutting_down = False
        self.started = now()
        self.hosts = {h.name: h for h in net.hosts}
        self.host_info = [
            {"name": h.name, "ip": h.IP(), "mac": h.MAC()} for h in net.hosts
        ]
        self.jobs = {}
        self.pingall_jobs = {}
        self.udp_jobs = {}
        self.rebuild_jobs = {}
        self._lock = threading.Lock()
        self._net_lock = threading.RLock()   # 保护 net/hosts 的替换与使用
        self._rebuild_lock = threading.Lock()
        self._stop = threading.Event()
        # T23：嵌入 P3 流量引擎（真实 iperf）。测试/旧模式可不启用。
        self.p3_supported_hosts = tuple(p3_supported_hosts or ())
        self.p3_engine_port = int(p3_engine_port or 0)
        self.p3_engine = None
        self.p3_server = None
        self.p3_thread = None
        self.p3_ready = False
        self.p3_reason = "P3 流量引擎尚未启用"
        self.p3_engine_url = ""
        self.p3_checks = {}
        self.p3_validated_at = None
        self.p3_expected_flows = None
        threading.Thread(target=self._reaper, daemon=True).start()

    def _reaper(self):
        # 页面关掉后持续 ping 会一直跑；超过 90 秒没状态轮询就停掉
        while not self._stop.wait(10):
            cutoff = now() - JOB_IDLE_TIMEOUT
            with self._lock:
                stale = [j for j in self.jobs.values()
                         if j.running and j.last_poll < cutoff]
            for job in stale:
                try:
                    job.stop(wait=1.0)
                except Exception:
                    pass

    def _assert_ready(self):
        if self.rebuilding:
            raise ApiError(409, "拓扑正在重建，请稍后重试")

    def get_host(self, name):
        self._assert_ready()
        if not isinstance(name, str):
            raise ApiError(400, "主机名必须是字符串")
        host = self.hosts.get(name)
        if host is None:
            known = ", ".join(sorted(self.hosts)) or "（空）"
            raise ApiError(400, "未知主机 %r；可用主机：%s" % (name, known))
        return host

    # ------------------------------------------------------------------
    # P3 流量引擎（T23：嵌入 agent，监听 127.0.0.1:8090）
    # ------------------------------------------------------------------
    def p3_hosts(self):
        """只把 supported_hosts 暴露给引擎；每次重建后重新生成，不缓存 Host。"""
        from types import SimpleNamespace
        result = {}
        with self._net_lock:
            for name, host in self.hosts.items():
                if name not in self.p3_supported_hosts:
                    continue
                try:
                    result[name] = SimpleNamespace(
                        popen=host.popen, ip=host.IP())
                except Exception:
                    # 主机尚未拿到 IP 时先跳过，下一次重建/刷新再补
                    continue
        return result

    def start_p3_engine(self, ryu_rest=None, port=None):
        if self.p3_engine is not None:
            return True
        if not self.p3_supported_hosts:
            self.p3_reason = "未配置 P3 supported hosts"
            return False
        hosts = self.p3_hosts()
        if not hosts:
            self.p3_reason = "当前拓扑没有 h1..h4，P3 流量引擎未启动"
            return False
        try:
            from backend.p3_traffic import control_server
            from backend.p3_traffic.engine import HttpRouteClient, TrafficEngine
            from backend.p3_traffic.process_manager import ProcessManager
        except Exception as exc:      # 缺文件/依赖问题不应拖垮 ping
            self.p3_reason = "P3 流量引擎导入失败：%s" % exc
            return False
        base = (ryu_rest or self.ryu_rest or "").rstrip("/")
        engine = TrafficEngine(
            hosts,
            route_client=HttpRouteClient(base=base or None),
            process_manager=ProcessManager(register_atexit=False),
        )
        listen_port = int(port or self.p3_engine_port or 8090)
        try:
            server, thread = control_server.start_in_thread(
                engine, host="127.0.0.1", port=listen_port)
        except OSError as exc:
            self.p3_reason = "P3 引擎端口 %d 起不来：%s" % (listen_port, exc)
            return False
        except Exception as exc:
            self.p3_reason = "P3 引擎启动失败：%s" % exc
            return False
        engine.set_readiness(lambda: (bool(self.p3_ready), self.p3_reason))
        self.p3_engine = engine
        self.p3_server = server
        self.p3_thread = thread
        addr = server.server_address
        self.p3_engine_url = "http://%s:%d" % (addr[0], addr[1])
        self.p3_ready = False
        self.p3_reason = "引擎已启动，等待 P3 拓扑安全校验"
        print("[agent] P3 流量引擎已启动：%s（主机 %s）"
              % (self.p3_engine_url, ", ".join(sorted(hosts))), flush=True)
        return True

    def p3_status_snapshot(self):
        engine = self.p3_engine
        if engine is None:
            return {
                "running": False,
                "active_flows": 0,
                "engine_url": self.p3_engine_url,
                "ready": False,
                "p3_ready": False,
                "reason": self.p3_reason,
                "checks": self.p3_checks,
                "validated_at": self.p3_validated_at,
                "expected_default_flows": self.p3_expected_flows,
            }
        try:
            status = engine.status()
            running = bool(status.get("running"))
            active = int(status.get("active_flows") or 0)
        except Exception as exc:
            return {
                "running": False,
                "active_flows": 0,
                "engine_url": self.p3_engine_url,
                "ready": True,
                "p3_ready": False,
                "reason": "引擎状态读取失败：%s" % exc,
                "checks": self.p3_checks,
                "validated_at": self.p3_validated_at,
                "expected_default_flows": self.p3_expected_flows,
            }
        return {
            "running": running,
            "active_flows": active,
            "engine_url": self.p3_engine_url,
            "ready": True,          # 基础设施就绪（引擎已嵌入）
            "p3_ready": bool(self.p3_ready),   # 拓扑安全校验通过
            "reason": self.p3_reason,
            "checks": self.p3_checks,
            "validated_at": self.p3_validated_at,
            "expected_default_flows": self.p3_expected_flows,
        }

    def validate_p3(self, spec=None, allow_rebuilding=False,
                    allow_non_baseline=False):
        """T26：P3 压测安全校验。

        只检查，不改网络；结果缓存到 health 的 p3_traffic.p3_ready/checks。
        手动拓扑仍可 apply 与 ping/UDP，只是 p3_ready=false 时禁止压测。
        """
        checks = {}
        with self._net_lock:
            rebuilding = self.rebuilding
            net = self.net
            hosts = dict(self.hosts)
            spec = spec or self.spec
        if rebuilding and not allow_rebuilding:
            return self._record_p3_validation(
                False, "拓扑正在重建，暂不可校验", checks)
        if spec is None or net is None:
            return self._record_p3_validation(
                False, "当前没有可用网络", checks)

        spec_hosts = {h["name"]: h for h in spec.get("hosts", [])}
        required = ("h1", "h2", "h3", "h4")
        missing = [name for name in required
                   if name not in spec_hosts or name not in hosts]
        checks["hosts"] = {
            "ok": not missing,
            "detail": "h1..h4 均存在" if not missing
                      else "缺少主机：%s" % ", ".join(missing),
        }

        mac_errors = []
        for name in ("h1", "h4"):
            expected = P3_REQUIRED_HOST_MACS[name]
            item = spec_hosts.get(name)
            if not item:
                continue
            actual_spec = str(item.get("mac") or "").lower()
            host = hosts.get(name)
            actual_host = ""
            if host is not None:
                try:
                    actual_host = str(host.MAC() or "").lower()
                except Exception:
                    actual_host = ""
            if actual_spec != expected or (actual_host and actual_host != expected):
                mac_errors.append("%s MAC=%s（需 %s）"
                                  % (name, actual_host or actual_spec, expected))
        checks["macs"] = {
            "ok": not mac_errors,
            "detail": "h1/h4 MAC 正确" if not mac_errors
                      else "；".join(mac_errors),
        }

        # P3 控制器在运行期动态重建非基线拓扑时，路由图可能只保留了交换机
        # 节点（/api/route 报未知主机），此时即使 default flows 数字对，
        # 压测结果也不可信。只有启动基线拓扑允许 P3 压测；其它拓扑请用
        # start_all.py --spec 以它作为基线启动。
        baseline_ok = True
        if (self.baseline_spec is not None and
                isinstance(self.baseline_spec, dict) and
                self.baseline_spec.get("switches")):
            try:
                baseline_ok = (topology_signature(spec) ==
                               topology_signature(self.baseline_spec))
            except Exception:
                baseline_ok = False
        if allow_non_baseline:
            # T35 一次性录制专用：函数内部只在本机 Flask 调用，不暴露给
            # 普通压测路径；录制器会在启动后严格检查 active_flows > 0。
            baseline_ok = True
        checks["baseline"] = {
            "ok": baseline_ok,
            "detail": ("当前拓扑等于启动基线，可用于 P3 压测"
                       if baseline_ok and not allow_non_baseline else
                       ("录制模式：临时允许非基线拓扑" if baseline_ok else
                        "当前拓扑是运行期应用的非基线拓扑；P3 路由图/结果可能"
                        "不完整。请用 start_all.py --spec 以该拓扑作为启动基线"
                        "后重试。")),
        }

        bad_bw = []
        for link in spec.get("links", []):
            try:
                bw = float(link.get("bw"))
            except (TypeError, ValueError):
                bw = None
            if bw is None or abs(bw - 10.0) > 0.01:
                bad_bw.append("%s-%s" % (link.get("a"), link.get("b")))
        checks["bw"] = {
            "ok": not bad_bw,
            "detail": "全部链路 10 Mbps" if not bad_bw
                      else "存在非 10 Mbps 链路 %d 条（如 %s）"
                           % (len(bad_bw), bad_bw[0]),
        }

        ping_loss = None
        ping_error = None
        if not missing:
            try:
                h1 = net.get("h1")
                h4 = net.get("h4")
                ping_loss = float(net.ping([h1, h4]))
            except Exception as exc:
                ping_error = str(exc)
        checks["ping"] = {
            "ok": ping_loss == 0.0,
            "loss": ping_loss,
            "detail": ("h1↔h4 丢包 %.1f%%" % ping_loss
                       if ping_loss is not None
                       else "h1↔h4 ping 失败：%s" % (ping_error or "未知")),
        }

        expected_switches = len(spec.get("switches", []))
        expected_flows = P3_DEFAULT_FLOWS_PER_SWITCH * expected_switches
        self.p3_expected_flows = expected_flows
        installed = None
        p3_ok = False
        p3_detail = "P3 流量引擎未启用"
        if self.p3_engine is not None:
            try:
                health = self._p3_get("/api/health")
                topo = health.get("topology") or {}
                algo = self._p3_get("/api/algo/status")
                installed = algo.get("default_flows_installed")
                installed = int(installed) if installed is not None else -1
                p3_ok = (bool(topo.get("ready")) and
                         int(topo.get("switches") or 0) == expected_switches and
                         installed == expected_flows)
                p3_detail = ("P3 topology ready；default flows %d/%d"
                             % (installed, expected_flows))
                if not p3_ok:
                    p3_detail = ("P3 topology ready=%s switches=%s/%s "
                                 "default_flows=%s/%s"
                                 % (topo.get("ready"),
                                    topo.get("switches"), expected_switches,
                                    installed, expected_flows))
            except Exception as exc:
                p3_detail = "P3 控制器不可达：%s" % exc
        checks["p3"] = {
            "ok": p3_ok,
            "detail": p3_detail,
            "installed_default_flows": installed,
            "expected_default_flows": expected_flows,
        }

        order = ("baseline", "hosts", "macs", "bw", "ping", "p3")
        reason = "P3 压测可用"
        ready = True
        for key in order:
            if not checks[key]["ok"]:
                ready = False
                reason = checks[key]["detail"]
                break
        return self._record_p3_validation(
            ready, reason, checks, installed)

    def _record_p3_validation(self, ready, reason, checks, installed=None):
        self.p3_ready = bool(ready)
        self.p3_reason = reason
        self.p3_checks = checks
        self.p3_validated_at = time.time()
        return {
            "ok": True,
            "p3_ready": bool(ready),
            "reason": reason,
            "checks": checks,
            "expected_default_flows": self.p3_expected_flows,
            "installed_default_flows": installed,
        }

    def stop_p3_engine_flows(self):
        """重建/退出前停止引擎流量；控制服务保留，等待 replace_hosts。"""
        engine = self.p3_engine
        if engine is None:
            self.p3_ready = False
            return
        try:
            engine.stop()
        except Exception as exc:
            print("[agent] 停止 P3 流量引擎失败：%s" % exc, flush=True)
        self.p3_ready = False
        self.p3_reason = "P3 流量引擎已停止"

    def clear_p3_hosts(self, reason):
        """重建失败/回滚后清空 host adapter，防止旧 Host 被再次使用。"""
        engine = self.p3_engine
        if engine is not None:
            try:
                engine.replace_hosts({})
            except Exception:
                pass
        self.p3_ready = False
        self.p3_reason = reason

    def shutdown_p3_engine(self):
        engine = self.p3_engine
        server = self.p3_server
        thread = self.p3_thread
        self.p3_engine = None
        self.p3_server = None
        self.p3_thread = None
        self.p3_ready = False
        if engine is not None:
            try:
                engine.stop()
            except Exception:
                pass
        if server is not None:
            try:
                from backend.p3_traffic import control_server
                control_server.shutdown(server, thread)
            except Exception:
                pass
        self.p3_reason = "P3 流量引擎已停止"

    def _check_pair(self, src, dst):
        src_host = self.get_host(src)
        dst_host = self.get_host(dst)
        if src_host is dst_host:
            raise ApiError(400, "源和目的不能是同一台主机")
        return src_host, dst_host

    def _ping_cmd(self, dst_ip, count=None, timeout=None, size=None, interval=None):
        cmd = ["env", "LC_ALL=C", "ping", "-n"]
        if size is not None:
            cmd += ["-s", str(size)]
        if count is not None:
            cmd += ["-c", str(count), "-i", str(interval if interval is not None else 0.2),
                    "-W", str(timeout)]
        else:
            # -O 让丢包也产生一行 "no answer yet for icmp_seq=N"，
            # 持续 ping 的 sent/loss 在运行中才是准的
            cmd += ["-O", "-i", str(interval if interval is not None else 1)]
        cmd.append(dst_ip)
        return cmd

    def ping_once(self, src, dst, count, timeout, size=None, interval=None):
        src_host, dst_host = self._check_pair(src, dst)
        cmd = self._ping_cmd(dst_host.IP(), count, timeout, size, interval)
        proc = src_host.popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        deadline = count * ((interval or 0.2) + timeout + 0.3) + 6.0
        try:
            out, _ = proc.communicate(timeout=deadline)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, _ = proc.communicate()
            raise ApiError(504, "ping 超时（>%.1fs）" % deadline)
        parsed = parse_ping_output(out)
        if parsed["sent"] is None:
            raise ApiError(502, "ping 没有产生可解析的结果：%s" % (out or "").strip()[:300])
        return {
            "src": src_host.name,
            "dst": dst_host.name,
            "dst_ip": dst_host.IP(),
            "command": " ".join(cmd),
            "size": size,
            "interval_s": interval,
            **parsed,
            "output": (out or "").strip()[-1500:],
        }

    def start_job(self, src, dst, size=None, interval=None):
        src_host, dst_host = self._check_pair(src, dst)
        with self._lock:
            self._prune_jobs_locked()
            if len(self.jobs) >= MAX_JOBS:
                # 名额满了先丢已结束的旧任务；真正还在跑的才拒绝
                self._prune_jobs_locked(force=True)
            if len(self.jobs) >= MAX_JOBS:
                raise ApiError(429, "同时运行的 ping 任务太多（上限 %d）" % MAX_JOBS)
        cmd = self._ping_cmd(dst_host.IP(), size=size, interval=interval)
        proc = src_host.popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        job = PingJob(src_host, dst_host, proc, cmd)
        job.size = size
        job.interval = interval
        with self._lock:
            self.jobs[job.id] = job
        return job

    # ---------- PingAll ----------
    def start_pingall(self, count, timeout, size, interval,
                      duration=10.0, parallel=4):
        self._assert_ready()
        hosts = list(self.hosts.values())
        if len(hosts) < 2:
            raise ApiError(400, "PingAll 至少需要两台主机")
        pairs = [(hosts[i], hosts[j])
                 for i in range(len(hosts)) for j in range(i + 1, len(hosts))]
        with self._lock:
            self._prune_pingall_locked()
            if len(self.pingall_jobs) >= MAX_PINGALL_JOBS:
                # 名额满了先丢已结束的旧任务；真正还在跑的才拒绝
                self._prune_pingall_locked(force=True)
            if len(self.pingall_jobs) >= MAX_PINGALL_JOBS:
                raise ApiError(429, "同时运行的 PingAll 任务太多（上限 %d）" % MAX_PINGALL_JOBS)
        job = PingAllJob(self, pairs, count, timeout, size, interval,
                         duration=duration, parallel=parallel)
        with self._lock:
            self.pingall_jobs[job.id] = job
        return job

    def _prune_pingall_locked(self, force=False):
        cutoff = now() - JOB_RETENTION
        for job_id, job in list(self.pingall_jobs.items()):
            if not job.running and job.finished and job.finished < cutoff:
                del self.pingall_jobs[job_id]
        if force:
            finished = sorted(
                ((j.finished or now(), jid) for jid, j in self.pingall_jobs.items()
                 if not j.running),
            )
            while len(self.pingall_jobs) >= MAX_PINGALL_JOBS and finished:
                del self.pingall_jobs[finished.pop(0)[1]]

    def get_pingall(self, job_id):
        with self._lock:
            job = self.pingall_jobs.get(job_id)
        if job is None:
            raise ApiError(404, "没有这个 PingAll 任务：%s" % job_id)
        return job

    def stop_pingall(self, job_id):
        return self.get_pingall(job_id).stop()

    # ---------- 单向 UDP ----------
    def start_udp(self, src, dst, count, size, interval):
        self._assert_ready()
        src_host, dst_host = self._check_pair(src, dst)
        with self._lock:
            self._prune_udp_locked()
            if len(self.udp_jobs) >= MAX_UDP_JOBS:
                # 名额满了先丢已结束的旧任务；真正还在跑的才拒绝
                self._prune_udp_locked(force=True)
            if len(self.udp_jobs) >= MAX_UDP_JOBS:
                raise ApiError(429, "同时运行的 UDP 任务太多（上限 %d）" % MAX_UDP_JOBS)
        job = UdpJob(src_host, dst_host, count, size, interval)
        with self._lock:
            self.udp_jobs[job.id] = job
        return job

    def _prune_udp_locked(self, force=False):
        cutoff = now() - JOB_RETENTION
        for job_id, job in list(self.udp_jobs.items()):
            if not job.running and job.finished and job.finished < cutoff:
                del self.udp_jobs[job_id]
        if force:
            finished = sorted(
                ((j.finished or now(), jid) for jid, j in self.udp_jobs.items()
                 if not j.running),
            )
            while len(self.udp_jobs) >= MAX_UDP_JOBS and finished:
                del self.udp_jobs[finished.pop(0)[1]]

    def get_udp(self, job_id):
        with self._lock:
            job = self.udp_jobs.get(job_id)
        if job is None:
            raise ApiError(404, "没有这个 UDP 任务：%s" % job_id)
        return job

    def stop_udp(self, job_id):
        return self.get_udp(job_id).stop()

    def _prune_jobs_locked(self, force=False):
        cutoff = now() - JOB_RETENTION
        for job_id, job in list(self.jobs.items()):
            if not job.running and job.finished and job.finished < cutoff:
                del self.jobs[job_id]
        if force:
            finished = sorted(
                ((j.finished, jid) for jid, j in self.jobs.items() if not j.running),
            )
            while len(self.jobs) >= MAX_JOBS and finished:
                del self.jobs[finished.pop(0)[1]]

    def get_job(self, job_id):
        with self._lock:
            job = self.jobs.get(job_id)
            if job is not None:
                job.last_poll = now()
        if job is None:
            raise ApiError(404, "没有这个 ping 任务：%s" % job_id)
        return job

    def stop_job(self, job_id):
        job = self.get_job(job_id)
        return job.stop()

    def list_jobs(self):
        with self._lock:
            jobs = list(self.jobs.values())
        return [j.snapshot() for j in jobs]

    def stop_jobs(self):
        """停掉所有后台任务；重建流程用它，不触发整体退出。"""
        with self._lock:
            jobs = (list(self.jobs.values()) + list(self.pingall_jobs.values())
                    + list(self.udp_jobs.values()))
        for job in jobs:
            try:
                job.stop(wait=1.0)
            except Exception:
                pass

    def stop_all(self):
        self._stop.set()
        self.stop_jobs()

    # -------------------------------------------------------------- 重建
    def start_rebuild(self, raw_spec):
        if not self.allow_rebuild:
            raise ApiError(
                409,
                "以 CLI 模式运行时不允许在线重建，请用 --no-cli 重启代理",
            )
        try:
            spec = normalize_spec(raw_spec)
        except SpecError as exc:
            raise ApiError(422, "拓扑不合法：%s" % exc)
        with self._rebuild_lock:
            if self.rebuilding:
                raise ApiError(409, "已有重建任务正在进行")
            self.rebuilding = True
        job = RebuildJob(spec)
        with self._lock:
            self.rebuild_jobs[job.id] = job
            while len(self.rebuild_jobs) > MAX_REBUILD_JOBS:
                oldest = min(self.rebuild_jobs,
                             key=lambda k: self.rebuild_jobs[k].started)
                if oldest == job.id:
                    break
                del self.rebuild_jobs[oldest]
        try:
            threading.Thread(
                target=self._rebuild_worker, args=(job, spec), daemon=True
            ).start()
        except Exception as exc:
            with self._rebuild_lock:
                self.rebuilding = False
            job.finish("failed", error="无法启动重建线程：%s" % exc)
            raise ApiError(500, "无法启动重建线程：%s" % exc)
        return job

    def start_reset(self):
        if not self.allow_rebuild:
            raise ApiError(
                409,
                "以 CLI 模式运行时不允许在线重建，请用 --no-cli 重启代理",
            )
        if self.baseline_spec is None:
            raise ApiError(400, "启动时没有指定基线 spec，无法重置")
        return self.start_rebuild(self.baseline_spec)

    def get_rebuild(self, job_id):
        with self._lock:
            job = self.rebuild_jobs.get(job_id)
        if job is None:
            raise ApiError(404, "没有这个重建任务：%s" % job_id)
        return job

    def _rebuild_worker(self, job, spec):
        old_spec = self.spec
        try:
            job.set_stage("stopping_jobs")
            if self.p3_engine is not None:
                job.log("停止 P3 流量引擎的 iperf 流")
                self.stop_p3_engine_flows()
                if not self._wait_p3_active_zero():
                    job.p3_ready = False
                    job.p3_reason = "P3 引擎仍有活跃流，重建已中止"
                    job.log(job.p3_reason)
                    job.finish("failed", error=job.p3_reason)
                    return
                job.log("P3 引擎 active_flows 已归零")
            job.log("停止所有 Ping / PingAll / UDP 任务")
            self.stop_jobs()

            job.set_stage("backing_up")
            if old_spec is not None:
                try:
                    save_spec_file(LAST_GOOD_SPEC, old_spec)
                    job.log("已备份当前拓扑 → run/last-good-topology.json")
                except OSError as exc:
                    job.log("备份当前拓扑失败（继续）：%s" % exc)

            job.set_stage("stopping_net")
            with self._net_lock:
                old_net = self.net
                self.net = None
                self.hosts = {}
                self.host_info = []
            if old_net is None:
                job.log("没有正在运行的网络，跳过停止")
            else:
                try:
                    old_net.stop()
                    job.log("旧网络已停止")
                except Exception as exc:
                    job.log("旧网络停止时出错（继续）：%s" % exc)
            if self.p3_engine is not None:
                self.clear_p3_hosts("拓扑重建中，P3 引擎等待新主机表")

            if self._shutting_down:
                job.log("代理正在退出，取消重建")
                self.clear_p3_hosts("代理退出，P3 引擎已停止")
                job.finish("failed", error="代理正在退出，重建已取消")
                return

            job.set_stage("building")
            try:
                new_net = build_network(
                    spec, self.controller_ip, self.controller_port
                )
                job.log(
                    "已构建拓扑 %s：%d 台交换机 / %d 台主机 / %d 条链路"
                    % (spec.get("name"), len(spec["switches"]),
                       len(spec["hosts"]), len(spec["links"]))
                )
                job.set_stage("starting")
                new_net.start()
                job.log("新网络已启动")
            except Exception as exc:
                job.log("构建/启动失败：%s" % exc)
                return self._rollback(job, old_spec, exc)

            try:
                spec = refresh_ports_from_net(new_net, spec)
            except Exception as exc:
                job.log("读回端口失败（沿用 spec）：%s" % exc)

            with self._net_lock:
                self.net = new_net
                self.spec = spec
                self.hosts = {h.name: h for h in new_net.hosts}
                self.host_info = [
                    {"name": h.name, "ip": h.IP(), "mac": h.MAC()}
                    for h in new_net.hosts
                ]
            with self._net_lock:
                names = ", ".join(sorted(self.hosts)) or "（空）"
            job.log("主机表已刷新：%s" % names)

            if self.p3_engine is not None:
                try:
                    hosts = self.p3_hosts()
                    self.p3_engine.replace_hosts(hosts)
                    self.p3_ready = bool(hosts)
                    self.p3_reason = (
                        "引擎已换用新主机表（%s）" % ", ".join(sorted(hosts))
                        if hosts else "新拓扑没有 h1..h4，P3 压测不可用")
                    job.log("P3 引擎主机表已替换：%s"
                            % (", ".join(sorted(hosts)) or "（空）"))
                except Exception as exc:
                    self.p3_ready = False
                    self.p3_reason = "P3 引擎主机表替换失败：%s" % exc
                    job.log("P3 引擎主机表替换失败：%s" % exc)

            job.set_stage("waiting_ryu")
            self._wait_for_ryu(spec, job)

            # 先同步发一轮 ARP/ICMP，让 P3 控制器发现全部主机；默认流依赖它。
            job.set_stage("warming_hosts")
            self._warm_hosts(new_net, job)

            if self.p3_engine is not None:
                job.set_stage("waiting_p3")
                ok, reason = self._wait_for_p3_ready(spec, job, net=new_net)
                if ok:
                    job.set_stage("warming_p3")
                    warm_ok = self._warm_p3_pair(new_net, job)
                    self.p3_ready = bool(warm_ok)
                    self.p3_reason = (
                        reason if warm_ok
                        else "%s；h1→h4 warm ping 未通过" % reason)
                else:
                    self.p3_ready = False
                    self.p3_reason = reason
                    job.log("P3 就绪门未通过（拓扑仍可用于 ping/UDP）：%s"
                            % reason)
                job.p3_ready = self.p3_ready
                job.p3_reason = self.p3_reason
            else:
                self.p3_ready = False
                self.p3_reason = "P3 流量引擎未启用"
                job.p3_ready = False
                job.p3_reason = self.p3_reason

            # T26：最终以完整安全校验为准（主机/MAC/带宽/ping/P3 门）。
            result = self.validate_p3(spec, allow_rebuilding=True)
            job.p3_ready = result["p3_ready"]
            job.p3_reason = result["reason"]
            job.log("P3 压测校验：%s（%s）"
                    % ("可用" if result["p3_ready"] else "不可用",
                       result["reason"]))

            try:
                save_spec_file(CURRENT_SPEC, spec)
            except OSError as exc:
                job.log("写入 run/current-topology.json 失败：%s" % exc)

            job.log("拓扑应用完成（P3 ready=%s）" % ("是" if self.p3_ready else "否"))
            job.finish("done", result_spec=spec)
        except Exception as exc:      # 兜底：任何未预期异常都走回滚
            job.log("重建异常：%s" % exc)
            self._rollback(job, old_spec, exc)
        finally:
            with self._rebuild_lock:
                self.rebuilding = False

    def _rollback(self, job, old_spec, error):
        if self._shutting_down:
            job.log("代理正在退出，不再回滚")
            self.clear_p3_hosts("代理退出，P3 引擎已停止")
            job.finish("failed", error="%s；代理正在退出，已跳过回滚" % error)
            return
        job.set_stage("rolling_back")
        job.log("尝试回滚到上一份可用拓扑")
        if old_spec is None:
            job.log("没有可回滚的拓扑")
            self.clear_p3_hosts("重建失败且无回滚拓扑，P3 引擎保持停止")
            job.finish("failed", error="%s；没有可回滚的拓扑，请重启代理" % error)
            return
        try:
            net = build_network(old_spec, self.controller_ip, self.controller_port)
            net.start()
            with self._net_lock:
                self.net = net
                self.spec = old_spec
                self.hosts = {h.name: h for h in net.hosts}
                self.host_info = [
                    {"name": h.name, "ip": h.IP(), "mac": h.MAC()}
                    for h in net.hosts
                ]
            job.rolled_back = True
            job.log("回滚成功，网络已恢复到「%s」" % old_spec.get("name"))
            self.clear_p3_hosts("拓扑重建失败/回滚，P3 引擎保持停止")
            job.p3_ready = False
            job.p3_reason = self.p3_reason
            job.finish(
                "failed",
                error="%s；已回滚到上一份可用拓扑" % error,
                result_spec=old_spec,
            )
        except Exception as exc:
            job.log("回滚失败：%s" % exc)
            with self._net_lock:
                self.net = None
                self.spec = None
                self.hosts = {}
                self.host_info = []
            self.clear_p3_hosts("回滚失败，P3 引擎保持停止")
            job.p3_ready = False
            job.p3_reason = self.p3_reason
            job.finish(
                "failed",
                error="%s；回滚也失败：%s。请重启代理" % (error, exc),
            )

    def _p3_get(self, path, timeout=2.0):
        if not self.ryu_rest:
            raise RuntimeError("未配置 P3 REST 地址")
        url = self.ryu_rest + path
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _wait_p3_active_zero(self, timeout=10.0):
        engine = self.p3_engine
        if engine is None:
            return True
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if int(engine.status().get("active_flows") or 0) == 0:
                    return True
            except Exception:
                pass
            time.sleep(0.2)
        return False

    def _wait_for_p3_ready(self, spec, job, net=None,
                           timeout=P3_READY_SECONDS):
        expected_switches = len(spec["switches"])
        expected_flows = P3_DEFAULT_FLOWS_PER_SWITCH * expected_switches
        deadline = time.time() + timeout
        last = "P3 topology 尚未 ready"
        next_note = time.time() + 3
        next_warm = time.time() + 3
        warmed_after_ready = False
        while time.time() < deadline:
            try:
                health = self._p3_get("/api/health")
                topo = health.get("topology") or {}
                switches = int(topo.get("switches") or 0)
                ready = bool(topo.get("ready"))
                algo = self._p3_get("/api/algo/status")
                installed = algo.get("default_flows_installed")
                installed = int(installed) if installed is not None else -1
                if ready and switches == expected_switches and installed == expected_flows:
                    if job:
                        job.log("P3 就绪：%d 台交换机，默认流 %d/%d"
                                % (switches, installed, expected_flows))
                    return True, "P3 topology ready，默认流 %d/%d" % (
                        installed, expected_flows)
                # 交换机已 ready 后至少重发一次全部主机对预热：
                # 1) 默认流不足时补齐 h2/h3；
                # 2) 默认流数量已够但 P3 路由图可能还停在“只有交换机”的旧图，
                #    重发 ping 触发 HostAdd/图重建，避免 /api/route 报未知 h1。
                now = time.time()
                if (net is not None and ready and
                        switches == expected_switches and
                        now >= next_warm and
                        (not warmed_after_ready or
                         installed != expected_flows)):
                    warmed_after_ready = True
                    next_warm = now + 5
                    if job:
                        job.log("P3 交换机已就绪，重发全部主机对预热（补齐主机图/默认流）")
                    self._warm_hosts(net, job)
                    # 预热可能触发 HostAdd 去抖，重新等 settled/默认流
                    continue
                last = ("P3 topology ready=%s switches=%s/%s default_flows=%s/%s"
                        % (ready, switches, expected_switches,
                           installed, expected_flows))
            except Exception as exc:
                last = "P3 未就绪：%s" % exc
            now = time.time()
            if now >= next_note:
                next_note = now + 5
                if job:
                    job.log(last)
            time.sleep(0.5)
        return False, last

    def _warm_p3_pair(self, net, job, attempts=3):
        """P3 就绪后重试 h1→h4；失败只降级 p3_ready，不让重建失败。"""
        try:
            h1 = net.get("h1")
            h4 = net.get("h4")
        except Exception:
            return False
        if h1 is None or h4 is None:
            return False
        for i in range(attempts):
            try:
                loss = net.ping([h1, h4])
                if loss == 0.0:
                    if job:
                        job.log("P3 warm ping h1→h4 成功（第 %d 次）" % (i + 1))
                    return True
                if job:
                    job.log("P3 warm ping h1→h4 丢包 %.1f%%（第 %d 次）"
                            % (loss, i + 1))
            except Exception as exc:
                if job:
                    job.log("P3 warm ping h1→h4 失败：%s" % exc)
            time.sleep(0.6)
        return False

    def _wait_for_ryu(self, spec, job):
        if not self.ryu_rest:
            job.log("未配置 Ryu REST 地址，跳过等待")
            return
        expected = {str(int(sw["dpid"])) for sw in spec["switches"]}
        deadline = time.time() + RYU_WAIT_SECONDS
        last_missing = None
        while time.time() < deadline:
            try:
                data = http_get_json(self.ryu_rest + "/stats/switches")
                got = {str(int(item)) for item in data} if isinstance(data, list) else set()
                missing = expected - got
                if not missing:
                    job.log("Ryu 已发现全部 %d 台交换机" % len(expected))
                    return
                if missing != last_missing:
                    job.log("等待 Ryu 发现交换机：还缺 %s"
                            % ", ".join(sorted(missing)))
                    last_missing = missing
            except (urllib.error.URLError, OSError, ValueError) as exc:
                if last_missing != "unreachable":
                    job.log("Ryu REST 暂不可达（%s），继续等待" % exc)
                    last_missing = "unreachable"
            time.sleep(1.5)
        job.log("等待 Ryu 超时（%ss）；重建仍视为成功，请检查 Ryu 是否在线"
                % RYU_WAIT_SECONDS)

    def _warm_hosts(self, net, job):
        """让每台主机都作为一次目的端被 ping，触发完整 ARP 发现。

        只 ping h1 时，P3 控制器可能只学到 h1 的目的位置；dumbbell/funnel
        这类重建后主机接点变化的拓扑会因此少装 h2/h3 的默认目的流，导致
        default_flows 永远达不到 4*N。这里改成所有有序主机对都各发 1 个包。
        """
        try:
            hosts = list(net.hosts)
            if len(hosts) < 2:
                return
            procs = []
            pairs = 0
            for src in hosts:
                for dst in hosts:
                    if src is dst:
                        continue
                    try:
                        procs.append(src.popen(
                            ["env", "LC_ALL=C", "ping", "-n", "-c", "1",
                             "-W", "1", dst.IP()],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            text=True,
                        ))
                        pairs += 1
                    except Exception:
                        pass
            time.sleep(2.0)
            for proc in procs:
                try:
                    if proc.poll() is None:
                        proc.terminate()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
            job.log("已发送 ARP 预热 ping（%d 对主机）" % pairs)
        except Exception as exc:
            job.log("ARP 预热失败（不影响重建结果）：%s" % exc)

    def close(self):
        # 重建线程还在跑时先让它收尾，避免退出后又被它拉出一个新网络
        self._shutting_down = True
        deadline = time.time() + 30.0
        while self.rebuilding and time.time() < deadline:
            time.sleep(0.1)
        self.stop_all()
        # 先停引擎流量、再关控制端；main 之后才 net.stop()
        self.shutdown_p3_engine()

    def health(self):
        with self._lock:
            active = sum(1 for j in self.jobs.values() if j.running)
            active += sum(1 for j in self.pingall_jobs.values() if j.running)
            active += sum(1 for j in self.udp_jobs.values() if j.running)
        p3 = self.p3_status_snapshot()
        active += p3["active_flows"]
        with self._net_lock:
            n_hosts = len(self.hosts)
            spec_name = (self.spec or {}).get("name")
        return {
            "ok": True,
            "version": AGENT_VERSION,
            "uptime_s": round(now() - self.started, 1),
            "hosts": n_hosts,
            "jobs_active": active,
            "rebuilding": self.rebuilding,
            "spec": spec_name,
            "p3_traffic": p3,
        }


class Handler(BaseHTTPRequestHandler):
    server_version = "MininetAgent/" + AGENT_VERSION
    protocol_version = "HTTP/1.1"

    @property
    def agent(self):
        return self.server.agent

    def log_message(self, fmt, *args):
        sys.stderr.write("[agent] %s %s\n" % (self.address_string(), fmt % args))

    def _send_json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _read_json(self):
        length = self.headers.get("Content-Length")
        try:
            length = int(length or 0)
        except ValueError:
            raise ApiError(400, "Content-Length 不是整数")
        if length < 0 or length > MAX_BODY:
            raise ApiError(413, "请求体太大或长度非法")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ApiError(400, "请求体不是合法 JSON：%s" % e)
        if not isinstance(data, dict):
            raise ApiError(400, "请求体必须是 JSON 对象")
        return data

    def _dispatch(self, method):
        path = self.path.split("?", 1)[0]
        try:
            if method == "GET" and path == "/health":
                return self._send_json(200, self.agent.health())
            if method == "GET" and path == "/p3/validate":
                query = urllib.parse.parse_qs(
                    urllib.parse.urlparse(self.path).query)
                allow = str(query.get("allow_non_baseline", ["0"])[0]).lower()
                return self._send_json(200, self.agent.validate_p3(
                    allow_non_baseline=allow in ("1", "true", "yes")))
            if method == "GET" and path == "/hosts":
                return self._send_json(200, {"hosts": self.agent.host_info})
            if method == "GET" and path == "/spec":
                spec = self.agent.spec
                if spec is None:
                    raise ApiError(404, "当前是 --custom 启动，没有 spec")
                return self._send_json(200, {"ok": True, "spec": spec})
            if method == "POST" and path == "/topology/apply":
                body = self._read_json()
                raw = body.get("spec")
                if not isinstance(raw, dict):
                    raise ApiError(400, "请求体需要 {\"spec\": {...}}")
                job = self.agent.start_rebuild(raw)
                return self._send_json(202, {
                    "ok": True,
                    "job_id": job.id,
                    "status": job.status,
                    "stage": job.stage,
                })
            if method == "POST" and path == "/topology/reset":
                job = self.agent.start_reset()
                return self._send_json(202, {
                    "ok": True,
                    "job_id": job.id,
                    "status": job.status,
                    "stage": job.stage,
                })
            if path.startswith("/topology/apply/"):
                job_id = path[len("/topology/apply/"):]
                if "/" in job_id or not job_id:
                    raise ApiError(404, "未知路径")
                if method == "GET":
                    job = self.agent.get_rebuild(job_id)
                    return self._send_json(200, job.snapshot())
            if method == "GET" and path == "/ping":
                return self._send_json(200, {"jobs": self.agent.list_jobs()})
            if method == "POST" and path == "/ping":
                body = self._read_json()
                count = _int_in_range(body.get("count", 4), 1, 100, "count")
                timeout = _int_in_range(body.get("timeout", 1), 1, 10, "timeout")
                size = _int_in_range(body.get("size", 56), 8, 65000, "size")
                interval = _float_in_range(body.get("interval", 0.2), 0.2, 10, "interval")
                result = self.agent.ping_once(
                    body.get("src"), body.get("dst"), count, timeout, size, interval
                )
                return self._send_json(200, result)
            if method == "POST" and path == "/ping/start":
                body = self._read_json()
                size = _int_in_range(body.get("size", 56), 8, 65000, "size")
                interval = _float_in_range(body.get("interval", 1), 0.2, 10, "interval")
                job = self.agent.start_job(
                    body.get("src"), body.get("dst"), size, interval
                )
                return self._send_json(201, job.snapshot())
            if method == "POST" and path == "/pingall":
                body = self._read_json()
                count = _int_in_range(body.get("count", 2), 1, 20, "count")
                timeout = _int_in_range(body.get("timeout", 1), 1, 10, "timeout")
                size = _int_in_range(body.get("size", 56), 8, 65000, "size")
                interval = _float_in_range(body.get("interval", 0.2), 0.2, 10, "interval")
                duration = _float_in_range(body.get("duration", 10), 1, 60, "duration")
                parallel = _int_in_range(body.get("parallel", 4), 1, 6, "parallel")
                job = self.agent.start_pingall(
                    count, timeout, size, interval, duration, parallel
                )
                return self._send_json(201, job.snapshot())
            if path.startswith("/pingall/"):
                job_id = path[len("/pingall/"):]
                if "/" in job_id or not job_id:
                    raise ApiError(404, "未知路径")
                if method == "GET":
                    return self._send_json(200, self.agent.get_pingall(job_id).snapshot())
                if method == "DELETE":
                    return self._send_json(200, self.agent.stop_pingall(job_id))
            if method == "POST" and path == "/udp/start":
                body = self._read_json()
                count = _int_in_range(body.get("count", 20), 1, 10000, "count")
                size = _int_in_range(body.get("size", 512), 1, 65000, "size")
                interval = _float_in_range(body.get("interval", 0.05), 0.001, 10, "interval")
                try:
                    job = self.agent.start_udp(
                        body.get("src"), body.get("dst"), count, size, interval
                    )
                except ApiError:
                    raise
                except Exception as e:
                    raise ApiError(502, "UDP 任务启动失败：%s" % e)
                return self._send_json(201, job.snapshot())
            if path.startswith("/udp/"):
                job_id = path[len("/udp/"):]
                if "/" in job_id or not job_id:
                    raise ApiError(404, "未知路径")
                if method == "GET":
                    return self._send_json(200, self.agent.get_udp(job_id).snapshot())
                if method == "DELETE":
                    return self._send_json(200, self.agent.stop_udp(job_id))
            if path.startswith("/ping/"):
                job_id = path[len("/ping/"):]
                if "/" in job_id or not job_id:
                    raise ApiError(404, "未知路径")
                if method == "GET":
                    return self._send_json(200, self.agent.get_job(job_id).snapshot())
                if method == "DELETE":
                    return self._send_json(200, self.agent.stop_job(job_id))
            raise ApiError(404, "未知路径 %s" % path)
        except ApiError as e:
            self._send_json(e.code, {"error": e.message})
        except Exception as e:
            self.log_message("internal error: %r", e)
            self._send_json(500, {"error": "代理内部错误：%s" % e})

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_DELETE(self):
        self._dispatch("DELETE")


def _int_in_range(value, lo, hi, name):
    try:
        if isinstance(value, bool):
            raise ValueError
        n = int(value)
    except (TypeError, ValueError):
        raise ApiError(400, "%s 必须是整数" % name)
    if n < lo or n > hi:
        raise ApiError(400, "%s 必须在 %d..%d 之间" % (name, lo, hi))
    return n


def _float_in_range(value, lo, hi, name):
    try:
        if isinstance(value, bool):
            raise ValueError
        n = float(value)
    except (TypeError, ValueError):
        raise ApiError(400, "%s 必须是数字" % name)
    if n < lo or n > hi:
        raise ApiError(400, "%s 必须在 %s..%s 之间" % (name, lo, hi))
    return n


def load_topology(custom_path, topo_name):
    if not os.path.isfile(custom_path):
        sys.exit("自定义拓扑文件不存在：%s" % custom_path)
    spec = importlib.util.spec_from_file_location("mn_custom_topo", custom_path)
    if spec is None or spec.loader is None:
        sys.exit("无法加载自定义拓扑：%s" % custom_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    topos = getattr(module, "topos", None)
    if not isinstance(topos, dict) or topo_name not in topos:
        names = ", ".join(sorted(topos)) if isinstance(topos, dict) else "（没有 topos 字典）"
        sys.exit("拓扑 %r 不在 %s 中；可用：%s" % (topo_name, custom_path, names))
    entry = topos[topo_name]
    return entry() if callable(entry) else entry


def main():
    parser = argparse.ArgumentParser(
        description="Mininet 控制代理：启动拓扑并为可视化页面提供 ping 接口"
    )
    parser.add_argument("--spec", default=None,
                        help="拓扑 spec（JSON）。指定后支持 /topology/apply 在线重建")
    parser.add_argument("--baseline-spec", default=None,
                        help="重置用的基线 spec；默认与 --spec 相同")
    parser.add_argument("--custom", default=None,
                        help="旧式拓扑模块路径（与 --spec 二选一）")
    parser.add_argument("--topo", default="grid20", help="拓扑名（topos 字典的键）")
    parser.add_argument("--controller-ip", default="127.0.0.1")
    parser.add_argument("--controller-port", type=int, default=6633)
    parser.add_argument("--ryu-rest", default="http://127.0.0.1:8080",
                        help="Ryu REST 地址，重建后用它等待交换机上线")
    parser.add_argument("--p3-engine-port", type=int, default=8090,
                        help="内嵌 P3 流量引擎控制端口（仅回环）")
    parser.add_argument("--p3-hosts", default="h1,h2,h3,h4",
                        help="允许进入 P3 压测的主机（逗号分隔）")
    parser.add_argument("--no-p3", action="store_true",
                        help="不启动内嵌 P3 流量引擎（仅 ping/UDP 调试）")
    parser.add_argument("--port", type=int, default=9000, help="代理监听端口")
    parser.add_argument("--bind", default="127.0.0.1", help="只建议用回环地址")
    parser.add_argument("--no-cli", action="store_true", help="不进入 Mininet CLI")
    parser.add_argument("--no-stop-on-exit", action="store_true",
                        help="退出时保留网络（调试用）")
    args = parser.parse_args()

    if os.geteuid() != 0:
        sys.exit("需要 root 才能创建 Mininet 网络：sudo python3 %s ..." % sys.argv[0])
    if shutil.which("ping") is None:
        sys.exit("找不到 ping（请安装 iputils-ping）")
    if args.spec and args.custom:
        sys.exit("--spec 与 --custom 只能二选一")

    from mininet.cli import CLI
    from mininet.log import setLogLevel

    setLogLevel("info")

    spec = None
    if args.spec:
        try:
            spec = load_spec_file(args.spec)
        except SpecError as exc:
            sys.exit("spec 不合法：%s" % exc)
        baseline = spec
        if args.baseline_spec:
            try:
                baseline = load_spec_file(args.baseline_spec)
            except SpecError as exc:
                sys.exit("基线 spec 不合法：%s" % exc)
        print("[agent] 构建拓扑开始：%s（%d 交换机 / %d 主机 / %d 链路）"
              % (spec.get("name"), len(spec["switches"]),
                 len(spec["hosts"]), len(spec["links"])), flush=True)
        t_build = time.time()
        net = build_network(spec, args.controller_ip, args.controller_port)
        net.start()
        print("[agent] 构建完成，用时 %.1fs" % (time.time() - t_build), flush=True)
        print("拓扑来源     : %s（%s）" % (spec.get("name"), args.spec), flush=True)
    else:
        custom = args.custom or "/home/lab/project2/topo_20nodes.py"
        topo = load_topology(custom, args.topo)
        from mininet.net import Mininet
        from mininet.node import OVSKernelSwitch, RemoteController
        net = Mininet(topo=topo, controller=None, switch=OVSKernelSwitch,
                      build=False)
        net.addController(RemoteController(
            "c0", ip=args.controller_ip, port=args.controller_port))
        net.build()
        net.start()
        baseline = None
        print("拓扑来源     : %s（%s）" % (args.topo, custom))

    supported = tuple(
        name.strip() for name in args.p3_hosts.split(",") if name.strip())
    agent = Agent(
        net, spec=spec, baseline_spec=baseline,
        controller_ip=args.controller_ip, controller_port=args.controller_port,
        ryu_rest=args.ryu_rest,
        allow_rebuild=bool(spec) and args.no_cli,
        p3_supported_hosts=supported,
        p3_engine_port=args.p3_engine_port,
    )
    if args.no_p3:
        agent.p3_reason = "已用 --no-p3 禁用 P3 流量引擎"
    else:
        agent.start_p3_engine(args.ryu_rest, args.p3_engine_port)
    try:
        server = ThreadingHTTPServer((args.bind, args.port), Handler)
    except OSError as e:
        agent.stop_all()
        agent.shutdown_p3_engine()
        net.stop()
        sys.exit("代理端口 %d 起不来：%s" % (args.port, e))
    server.daemon_threads = True
    server.agent = agent
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    label = spec.get("name") if spec else args.topo
    print("=" * 62)
    print("Mininet 已启动：%s（%d 台主机 / %d 台交换机）"
          % (label, len(net.hosts), len(net.switches)))
    print("控制器       : %s:%d" % (args.controller_ip, args.controller_port))
    print("控制代理     : http://%s:%d" % (args.bind, args.port))
    if agent.p3_engine is not None:
        print("P3 流量引擎  : %s（主机 %s）"
              % (agent.p3_engine_url, ", ".join(sorted(agent.p3_hosts()))))
    else:
        print("P3 流量引擎  : 未启动（%s）" % agent.p3_reason)
    print("健康检查     : curl -s http://%s:%d/health" % (args.bind, args.port))
    if agent.allow_rebuild:
        print("在线重建     : 已启用（/topology/apply）")
    else:
        print("在线重建     : 未启用（需要 --spec 且以 --no-cli 运行）")
    print("=" * 62)

    try:
        if args.no_cli:
            while True:
                time.sleep(1)
        else:
            CLI(net)
    except KeyboardInterrupt:
        print("\n收到中断，正在清理…")
    finally:
        agent.close()
        server.shutdown()
        server.server_close()
        if not args.no_stop_on_exit:
            # 重建过的话，当前网络已经不是启动时那个 net 对象
            with agent._net_lock:
                current = agent.net
            if current is not None:
                current.stop()
        print("已退出")


if __name__ == "__main__":
    main()
