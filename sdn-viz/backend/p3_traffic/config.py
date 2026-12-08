# -*- coding: utf-8 -*-
"""P3 流量引擎的精简配置（运行时代码在 sdn-viz；P3 原文件用于离线实验）。

只保留 engine / process_manager / control_server 需要的常量，不复制 P3
的拓扑、算法与 Ryu 配置。全部值是 P3 small profile 的等价副本，因此
sdn-viz 预置的 p3_*.json 必须使用 10 Mbps 链路。
"""
from __future__ import annotations

import os

PROJECT_ROOT = os.environ.get("P3_ROOT", "/home/lab/project3")
LOGS_DIR = os.environ.get(
    "P3_LOGS_DIR", os.path.join(PROJECT_ROOT, "results", "logs"))
TRACES_DIR = os.environ.get(
    "P3_TRACES_DIR", os.path.join(PROJECT_ROOT, "results", "traces"))

DEFAULT_PROFILE = "small"
PROFILES = {
    "small": {
        "link_capacity_mbps": 10,
        "flow_rate_mbps": (1, 10),
        "mean_duration_s": 10.0,
        "mean_interarrival_s": 2.0,
        "max_concurrent_flows": 30,
    },
    "large": {
        "link_capacity_mbps": 50,
        "flow_rate_mbps": (1, 10),
        "mean_duration_s": 15.0,
        "mean_interarrival_s": 0.5,
        "max_concurrent_flows": 120,
    },
    "wide": {
        "link_capacity_mbps": 100,
        "flow_rate_mbps": (1, 10),
        "mean_duration_s": 15.0,
        "mean_interarrival_s": 0.3,
        "max_concurrent_flows": 200,
    },
}
PROFILE_NAMES = tuple(PROFILES)


def get_profile(name=None):
    """返回指定 profile 的副本；非法名字抛 KeyError。"""
    profile_name = DEFAULT_PROFILE if name is None else name
    if profile_name not in PROFILES:
        raise KeyError(
            "未知 profile %r，可选: %s" % (profile_name, ", ".join(PROFILE_NAMES)))
    profile = dict(PROFILES[profile_name])
    profile["name"] = profile_name
    profile["flow_rate_mbps"] = tuple(profile["flow_rate_mbps"])
    return profile


SEED = 20261114

# P3 flow_manager 用 ceil(duration+5) 作为 OpenFlow hard_timeout（uint16 ≤65535）。
MAX_FLOW_DURATION_S = 65530.0

# P3 控制器 REST（引擎只通过它 /api/route 选路/装流）。
API_PORT = int(os.environ.get("P3_API_PORT", "8080"))
ENGINE_HOST = os.environ.get("P3_ENGINE_HOST", "127.0.0.1")
ENGINE_PORT = int(os.environ.get("P3_ENGINE_PORT", "8090"))

IPERF_BIN = os.environ.get("P3_IPERF_BIN", "/usr/bin/iperf")
IPERF_UDP_PORT_MIN = 5001
IPERF_UDP_PORT_MAX = 5999
IPERF_POLL_INTERVAL_S = 0.5
IPERF_TERMINATE_TIMEOUT_S = 3.0
IPERF_STARTUP_GRACE_S = 0.2

ROUTE_RETRY_ATTEMPTS = 5
ROUTE_RETRY_DELAY_S = 1.0
TRACE_LAUNCH_WORKERS = 8
