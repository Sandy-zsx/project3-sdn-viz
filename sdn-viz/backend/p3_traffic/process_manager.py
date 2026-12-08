# -*- coding: utf-8 -*-
"""iperf 子进程注册表与回收（M4-01）。

为什么需要这一层
----------------
Mininet 的 ``Host.popen()`` 返回普通 ``subprocess.Popen``。只启动不回收会留下
僵尸进程；引擎又同时管理「每流一个 server + 一个 client」，必须能按流整体
停止。本模块只做三件事：

1. 启动时登记 ``(flow_id, role) -> Popen``，并持有日志文件句柄；
2. 周期 ``poll()``，已退出的立即 ``wait()`` 回收；
3. 停止时 ``terminate() -> wait(timeout) -> kill() -> wait()``，并关闭日志。

约束
----
- 不使用 ``shell=True``；命令一律是列表。
- 不在持锁状态下等待子进程退出，避免阻塞 ``status``/``stop``。
- psutil 只作为「子进程树兜底」；未安装时纯 ``Popen`` 也能工作。
- 注册表是进程内单例语义：同一个 ``ProcessManager`` 负责一次引擎运行。
"""

from __future__ import annotations

import atexit
import logging
import os
import signal
import subprocess
import threading
import time

try:  # 可选依赖：未安装时完全跳过子进程树清理
    import psutil
except ImportError:  # pragma: no cover - 取决于环境
    psutil = None

from . import config


class ManagedProcess(object):
    """一条被托管的 iperf 进程。"""

    __slots__ = ("flow_id", "role", "popen", "log_file", "returncode")

    def __init__(self, flow_id, role, popen, log_file=None):
        self.flow_id = str(flow_id)
        self.role = str(role)
        self.popen = popen
        self.log_file = log_file
        self.returncode = None

    @property
    def key(self):
        return (self.flow_id, self.role)

    def __repr__(self):
        return "<ManagedProcess %s/%s pid=%s>" % (
            self.flow_id, self.role, getattr(self.popen, "pid", "?"))


class ProcessManager(object):
    """线程安全的 Popen 注册表。"""

    def __init__(self, terminate_timeout_s=None, logger=None,
                 register_atexit=True):
        self.terminate_timeout_s = (
            config.IPERF_TERMINATE_TIMEOUT_S
            if terminate_timeout_s is None else float(terminate_timeout_s))
        self.logger = logger or logging.getLogger("p3.traffic.process")
        self._lock = threading.RLock()
        self._handles = {}
        self._previous_handlers = {}
        if register_atexit:
            atexit.register(self.stop_all, "atexit")

    # ------------------------------------------------------------------
    # 登记 / 查询
    # ------------------------------------------------------------------
    def register(self, flow_id, role, popen, log_file=None):
        """登记一条进程；同 key 的旧进程先停掉。"""
        handle = ManagedProcess(flow_id, role, popen, log_file)
        with self._lock:
            old = self._handles.pop(handle.key, None)
        if old is not None:
            self._terminate(old)
        with self._lock:
            self._handles[handle.key] = handle
        return handle

    def active_count(self):
        with self._lock:
            return len(self._handles)

    def active_flows(self):
        with self._lock:
            return sorted({key[0] for key in self._handles})

    def get(self, flow_id, role):
        with self._lock:
            return self._handles.get((str(flow_id), str(role)))

    # ------------------------------------------------------------------
    # 回收 / 停止
    # ------------------------------------------------------------------
    def poll_all(self):
        """回收已经退出的子进程；返回本次回收的句柄列表。"""
        with self._lock:
            items = list(self._handles.items())
        finished = []
        for key, handle in items:
            try:
                returncode = handle.popen.poll()
            except Exception as exc:                         # noqa: BLE001
                self.logger.warning("poll 失败 %s: %s", key, exc)
                continue
            if returncode is None:
                continue
            try:
                handle.popen.wait()
            except Exception as exc:                         # noqa: BLE001
                self.logger.warning("wait 失败 %s: %s", key, exc)
            handle.returncode = returncode
            with self._lock:
                if self._handles.get(key) is handle:
                    del self._handles[key]
            self._close_log(handle)
            finished.append(handle)
        return finished

    def stop(self, flow_id, role):
        """停止一 (flow_id, role)；返回实际停掉的进程数。"""
        key = (str(flow_id), str(role))
        with self._lock:
            handle = self._handles.pop(key, None)
        if handle is None:
            return 0
        self._terminate_handles([handle])
        return 1

    def stop_flow(self, flow_id):
        """停止一条流的全部进程（server/client）；返回数量。"""
        flow_id = str(flow_id)
        with self._lock:
            keys = [key for key in self._handles if key[0] == flow_id]
            handles = [self._handles.pop(key) for key in keys]
        return self._terminate_handles(handles)

    def stop_flows(self, flow_ids):
        """并发停止多条流的全部进程；返回数量。

        关键点：先对所有进程发 TERM，再统一等待。逐条 ``wait`` 会让
        30 条流 × 2 个 iperf 的退出时间线性叠加，stop 必然超过 Ryu 的
        2s 代理超时。
        """
        wanted = {str(flow_id) for flow_id in flow_ids}
        with self._lock:
            keys = [key for key in self._handles if key[0] in wanted]
            handles = [self._handles.pop(key) for key in keys]
        return self._terminate_handles(handles)

    def stop_all(self, reason="stop_all"):
        """停止注册表中的全部进程；幂等，可重复调用。"""
        with self._lock:
            handles = list(self._handles.values())
            self._handles.clear()
        if handles:
            self.logger.info("清理 %d 个子进程（%s）", len(handles), reason)
        return self._terminate_handles(handles)

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _terminate(self, handle):
        self._terminate_handles([handle])

    def _terminate_handles(self, handles):
        """先并发 TERM，再统一等待；超时未退出的升级 KILL。

        返回值是本次处理的进程数（不是仍然存活的进程数）。
        """
        if not handles:
            return 0

        alive = []
        for handle in handles:
            popen = handle.popen
            self._kill_tree(popen)
            try:
                returncode = popen.poll()
            except Exception:                                # noqa: BLE001
                returncode = None
            if returncode is None:
                try:
                    popen.terminate()
                except OSError:
                    pass
                alive.append(handle)
            else:
                try:
                    popen.wait()
                except OSError:
                    pass

        deadline = time.monotonic() + self.terminate_timeout_s
        stubborn = []
        for handle in alive:
            remaining = max(0.05, deadline - time.monotonic())
            try:
                handle.popen.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                stubborn.append(handle)
            except OSError:
                pass

        for handle in stubborn:
            try:
                handle.popen.kill()
            except OSError:
                pass
        for handle in stubborn:
            try:
                handle.popen.wait(timeout=1.0)
            except (subprocess.TimeoutExpired, OSError):
                self.logger.warning("进程 %s 在 kill 后仍未退出", handle)

        for handle in handles:
            try:
                handle.returncode = handle.popen.poll()
            except Exception:                                # noqa: BLE001
                handle.returncode = None
            self._close_log(handle)
        return len(handles)

    def _kill_tree(self, popen):
        """psutil 可用时，先杀 Popen 的全部子进程（兜底）。"""
        if psutil is None:
            return
        pid = getattr(popen, "pid", None)
        if not pid:
            return
        try:
            parent = psutil.Process(pid)
            children = parent.children(recursive=True)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return
        for child in children:
            try:
                child.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

    @staticmethod
    def _close_log(handle):
        log_file = handle.log_file
        handle.log_file = None
        if log_file is not None:
            try:
                log_file.close()
            except OSError:
                pass

    # ------------------------------------------------------------------
    # 信号（可选；run_project3 通常用自己的处理器调用 engine.stop）
    # ------------------------------------------------------------------
    def install_signal_handlers(self):
        """在主线程安装 SIGINT/SIGTERM 清理；非主线程调用时忽略。"""
        if threading.current_thread() is not threading.main_thread():
            return False
        for signum in (signal.SIGINT, signal.SIGTERM):
            self._previous_handlers[signum] = signal.getsignal(signum)
            signal.signal(signum, self._handle_signal)
        return True

    def _handle_signal(self, signum, frame):
        self.logger.warning("收到信号 %s，清理子进程", signum)
        self.stop_all("signal_%s" % signum)
        previous = self._previous_handlers.get(signum)
        if callable(previous) and previous not in (signal.SIG_DFL,
                                                   signal.SIG_IGN):
            return previous(signum, frame)
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)
