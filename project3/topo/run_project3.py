#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Project 3 root 启动器：Mininet 4×4 + pingall + 流量引擎 + 控制端（M4-05）。

前置（顺序不能反；``sudo mn -c`` 会 killall ryu-manager）::

    # 终端 1：控制器（非 root）
    /opt/ryu-venv/bin/ryu-manager --observe-links \\
        ryu.app.ofctl_rest /home/lab/project3/ryu_app/project3_controller.py

    # 终端 2：本脚本（root，同一个 venv）
    sudo env PYTHONPATH=/usr/lib/python3/dist-packages \\
        /opt/ryu-venv/bin/python /home/lab/project3/topo/run_project3.py \\
        --profile small --no-cli

本脚本只建网、触发主机发现、等待默认流就绪，并启动流量引擎控制端
``127.0.0.1:8090``；真正的流量由 ``POST /api/traffic/start``（Ryu 8080）
触发。退出时依次停止引擎（kill iperf + DELETE 流）、关闭控制端、``net.stop()``。

不要在本脚本运行后再执行 ``sudo mn -c``：它会连控制器一起杀掉。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config  # noqa: E402
from traffic import control_server  # noqa: E402
from traffic.engine import HttpRouteClient, TrafficEngine  # noqa: E402

CONTROLLER_BASE = "http://127.0.0.1:%d" % config.API_PORT
LOGGER = logging.getLogger("p3.run")


def _controller_json(path, timeout=2.0):
    url = CONTROLLER_BASE + path
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def wait_controller(timeout_s, expected_switches):
    """等 Ryu 看到完整拓扑；返回 health 字典或 ``None``。"""
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        try:
            health = _controller_json("/api/health")
            topo = health.get("topology", {})
            if (topo.get("ready")
                    and topo.get("switches") == expected_switches):
                return health
            last = topo
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last = exc
        time.sleep(1.0)
    LOGGER.error("控制器在 %.0fs 内未就绪：%s", timeout_s, last)
    return None


def wait_hosts_and_defaults(timeout_s, switch_count):
    """等待 4 台主机被发现、4×交换机数 条默认目的流安装完成。"""
    expected_defaults = len(config.HOST_ADDR) * switch_count
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        try:
            health = _controller_json("/api/health")
            algo = _controller_json("/api/algo/status")
            last = {
                "hosts": health.get("topology", {}).get("hosts"),
                "default_flows": algo.get("default_flows_installed"),
            }
            if (last["hosts"] == len(config.HOST_ADDR)
                    and last["default_flows"] == expected_defaults):
                return last
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last = exc
        time.sleep(1.0)
    LOGGER.error("主机/默认流在 %.0fs 内未就绪：%s", timeout_s, last)
    return None


def build_network(profile, topology="grid", controller_ip="127.0.0.1",
                  controller_port=6653):
    """建 Mininet 网络；缺 Mininet/PYTHONPATH 时给出可执行的提示。"""
    try:
        from mininet.link import TCLink
        from mininet.net import Mininet
        from mininet.node import OVSSwitch, RemoteController
    except ImportError as exc:
        raise RuntimeError(
            "无法导入 Mininet：%s\n"
            "请用：sudo env PYTHONPATH=/usr/lib/python3/dist-packages "
            "/opt/ryu-venv/bin/python %s ..." % (exc, __file__))

    from topo.topo_project3 import (Project3DumbbellTopo,
                                    Project3Topo)

    topo_class = (Project3DumbbellTopo if topology == "dumbbell"
                  else Project3Topo)
    net = Mininet(
        topo=topo_class(profile=profile),
        controller=lambda name: RemoteController(
            name, ip=controller_ip, port=controller_port),
        link=TCLink,
        switch=OVSSwitch,
    )
    net.start()
    return net


def engine_hosts(net):
    """把 Mininet Host 适配成引擎需要的 ``popen`` + ``ip``。"""
    hosts = {}
    for name in config.HOST_ADDR:
        host = net.get(name)
        hosts[name] = SimpleNamespace(popen=host.popen, ip=host.IP())
    return hosts


def _summary(net):
    return "Mininet 就绪：%d 交换机 / %d 主机（TCLink）" % (
        len(net.switches), len(net.hosts))


def _main(argv=None):
    parser = argparse.ArgumentParser(description="Project 3 Mininet 启动器")
    parser.add_argument("--profile", default=config.DEFAULT_PROFILE,
                        choices=list(config.PROFILE_NAMES))
    parser.add_argument("--topology", default="grid",
                        choices=("grid", "dumbbell"),
                        help="grid=4×4（默认）；dumbbell=左右哑铃双核心")
    parser.add_argument("--no-cli", action="store_true",
                        help="不进入 Mininet CLI，阻塞到 Ctrl+C")
    parser.add_argument("--controller-ip", default="127.0.0.1")
    parser.add_argument("--controller-port", type=int, default=6653)
    parser.add_argument("--ready-timeout", type=float, default=40.0)
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # 固定文件日志：引擎在 HTTP 线程里写日志，不能只依赖终端 tee；
    # 验收脚本从 results/logs/run_project3.log 读取路由/生命周期行。
    os.makedirs(config.LOGS_DIR, exist_ok=True)
    file_handler = logging.FileHandler(
        os.path.join(config.LOGS_DIR, "run_project3.log"), encoding="utf-8")
    file_handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(file_handler)
    LOGGER.info("run_project3 日志文件：%s",
                os.path.join(config.LOGS_DIR, "run_project3.log"))
    try:
        from mininet.log import setLogLevel
        setLogLevel("info")
    except ImportError:
        pass

    net = None
    engine = None
    server = None
    http_thread = None
    stop_event = threading.Event()

    def _on_signal(signum, _frame):
        LOGGER.warning("收到信号 %s，准备清理", signum)
        stop_event.set()

    try:
        net = build_network(args.profile, args.topology,
                            args.controller_ip, args.controller_port)
        LOGGER.info(_summary(net))
        LOGGER.info("拓扑类型：%s", args.topology)

        if args.topology == "grid":
            expected_switches = config.SWITCH_COUNT
        else:
            from topo.topo_project3 import DUMBBELL_SWITCHES
            expected_switches = len(DUMBBELL_SWITCHES)
        health = wait_controller(args.ready_timeout, expected_switches)
        if health is None:
            LOGGER.error(
                "Ryu 未就绪。检查终端 1 是否已启动，且没有在它之后跑 mn -c。")
            return 3

        LOGGER.info("pingall 触达 ARP（主机发现是流量驱动的）")
        loss = net.pingAll()
        LOGGER.info("pingall 完成：丢包 %.1f%%", float(loss))

        ready = wait_hosts_and_defaults(args.ready_timeout,
                                        expected_switches)
        if ready is None:
            LOGGER.error("主机或默认目的流未就绪，拒绝开始流量（fail-closed）")
            return 4
        LOGGER.info("拓扑就绪：4 主机 + %d 条默认目的流（%d 台交换机）",
                    ready["default_flows"], expected_switches)

        target = config.HOST_ADDR["h4"][0].split("/")[0]
        ping_output = net.get("h1").cmd("ping -c 4 -W 2 %s" % target)
        LOGGER.info("h1->h4 ping 结果：\n%s", ping_output.strip())

        engine = TrafficEngine(
            engine_hosts(net),
            route_client=HttpRouteClient(base=CONTROLLER_BASE, logger=LOGGER),
            logger=logging.getLogger("p3.traffic.engine"),
            log_dir=config.LOGS_DIR)
        try:
            server, http_thread = control_server.start_in_thread(
                engine, logger=logging.getLogger("p3.traffic.http"))
        except OSError as exc:
            LOGGER.error("流量引擎控制端 %s:%d 启动失败（端口被占用？）：%s",
                         config.ENGINE_HOST, config.ENGINE_PORT, exc)
            return 5
        LOGGER.info(
            "流量引擎控制端：http://%s:%d/status",
            server.server_address[0], server.server_address[1])
        LOGGER.info(
            "开始流量：curl -s -X POST http://127.0.0.1:%d/api/traffic/start "
            "-H 'Content-Type: application/json' -d '{\"profile\":\"%s\"}'",
            config.API_PORT, args.profile)

        if args.no_cli:
            signal.signal(signal.SIGINT, _on_signal)
            signal.signal(signal.SIGTERM, _on_signal)
            while not stop_event.wait(1.0):
                pass
        else:
            from mininet.cli import CLI
            try:
                CLI(net)
            except KeyboardInterrupt:
                LOGGER.info("收到 Ctrl+C，退出 CLI")
        return 0
    finally:
        if engine is not None:
            try:
                summary = engine.stop()
                LOGGER.info("引擎清理：%s", summary)
            except Exception:                                # noqa: BLE001
                LOGGER.exception("停止流量引擎失败")
        if server is not None:
            control_server.shutdown(server, http_thread)
        if net is not None:
            LOGGER.info("停止 Mininet")
            net.stop()
        LOGGER.info("清理完成")


if __name__ == "__main__":
    sys.exit(_main())
