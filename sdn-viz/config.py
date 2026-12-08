#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sdn-viz 运行配置。

所有地址都可以用环境变量覆盖；默认只监听回环地址，避免把实验环境暴露到局域网。
"""
import os
import re
import socket
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
SPEC_DIR = ROOT / "topology_specs"
RUN_DIR = ROOT / "run"

# 默认监听全网卡：宿主机（Windows）浏览器要能访问虚拟机的 8000。
# 这会把 /api/* 暴露到局域网，只在宿主-虚拟机隔离网络里这么用；
# 需要收回回环时用 --host 127.0.0.1 或 SDNVIZ_HOST=127.0.0.1。
HOST = os.environ.get("SDNVIZ_HOST", "0.0.0.0")
PORT = int(os.environ.get("SDNVIZ_PORT", "8000"))

# 上游：Ryu REST 与控制代理
RYU_BASE = os.environ.get("RYU_BASE", "http://127.0.0.1:8080").rstrip("/")
AGENT_BASE = os.environ.get("MININET_AGENT", "http://127.0.0.1:9000").rstrip("/")

RYU_TIMEOUT = float(os.environ.get("RYU_TIMEOUT", "5"))
AGENT_TIMEOUT = float(os.environ.get("AGENT_TIMEOUT", "60"))

# 拓扑 spec：当前网络的唯一真源（2026-11-20 起默认 P3 4x4）
DEFAULT_SPEC_PATH = os.environ.get(
    "SDNVIZ_SPEC", str(SPEC_DIR / "p3_grid4x4.json")
)

# P3 控制器 / 内嵌流量引擎（浏览器只经 Flask 访问）
P3_REST = os.environ.get("P3_REST", RYU_BASE).rstrip("/")
P3_ENGINE = os.environ.get("P3_ENGINE", "http://127.0.0.1:8090").rstrip("/")
P3_TIMEOUT = float(os.environ.get("P3_TIMEOUT", "5"))
P3_OFP_PORT = int(os.environ.get("P3_OFP_PORT", "6653"))
P3_SUPPORTED_HOSTS = tuple(
    name.strip() for name in os.environ.get(
        "P3_SUPPORTED_HOSTS", "h1,h2,h3,h4").split(",") if name.strip())
P3_TRACES = {
    "dumbbell": "trace_dumbbell_20261114.json",
    "single_sink_light": "trace_single_sink_20261114_light.json",
    "single_sink": "trace_single_sink_20261114.json",
    "heavy_4x4": "trace_20261114.json",
    "light_4x4": "trace_20261114_light.json",
}
P3_TRACE_DIR = os.environ.get(
    "P3_TRACE_DIR", "/home/lab/project3/results/traces")
# T35 一键录制专用 trace：h1/h2/h3 在 t=0 同时以 6 Mbps 发往 h4。
# 总输入 18 Mbps 打满 h4 的 10 Mbps 接入链路，避免演示窗口内出现
# “h1 还没开始发送 / 瓶颈只是一瞬黄色”的误导画面。
FUNNEL_TRACE_PATH = ROOT / "backend" / "p3_traces" / "funnel_all_to_h4.json"
CAPTURE_DIR = ROOT / "captures"

# DeepSeek（只从环境变量读取；绝不写进代码或日志）
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
DEEPSEEK_BASE = os.environ.get("DEEPSEEK_BASE", "https://api.deepseek.com").rstrip("/")
DEEPSEEK_TIMEOUT = float(os.environ.get("DEEPSEEK_TIMEOUT", "30"))


def ai_summary():
    """启动日志用的一句话自检：只暴露是否配置与模型名，绝不包含 key。"""
    if DEEPSEEK_API_KEY:
        return "AI：已配置（model=%s）" % DEEPSEEK_MODEL
    return "AI：未配置（设置 DEEPSEEK_API_KEY 后重启；生成按钮将禁用）"


def detect_lan_ip():
    """尽力找出本机在局域网里的 IPv4；找不到返回 None。

    顺序：ip route get（最快最准）→ UDP connect（不实际发包）→ gethostbyname。
    """
    try:
        out = subprocess.check_output(
            ["ip", "route", "get", "1.1.1.1"],
            text=True, stderr=subprocess.DEVNULL, timeout=2,
        )
        match = re.search(r"\bsrc\s+(\d+\.\d+\.\d+\.\d+)", out)
        if match:
            return match.group(1)
    except (OSError, subprocess.SubprocessError):
        pass

    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
        finally:
            sock.close()
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass

    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return None
