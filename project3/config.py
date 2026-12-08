# -*- coding: utf-8 -*-
"""Project 3 全局配置 —— 唯一参数源。

约定
----
- 容量单位 **Mbps**，时间单位 **秒**，利用率单位 **百分比 0-100**
  （允许 >100，表示链路被超卖；报告中必须标注，不要悄悄截断）。
- 拓扑、控制器、流量引擎、实验脚本都只能从本文件读取参数，
  **不允许**在算法或引擎里写死容量/速率/时长/并发上限。
- 模块级常量对应 ``DEFAULT_PROFILE``；运行时要切 profile 用 :func:`get_profile`。
- 本文件只依赖标准库，Python 3.9 可直接导入。

Profile 语义
-----------
``small``
    16 交换机、10 Mbps 链路、平均 5 条并发流；少量流量即可压出拥塞，
    适合快速验证算法与前端曲线。
``large``
    50 Mbps 链路 + 更短到达间隔 + 更多并发，适合更大拓扑的压测。
``wide``
    100 Mbps 链路，用于观察“高容量下需要多少并发才会拥塞”。

``MAX_CONCURRENT_FLOWS`` 是**安全阀**而不是目标并发：活跃流达到上限时，
新到达的流被跳过并计数；实际并发由“到达率 × 平均时长”决定。
"""

from __future__ import annotations

import os

# --------------------------------------------------------------------------
# 路径
# --------------------------------------------------------------------------
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
RESULTS_DIR = os.path.join(PROJECT_ROOT, "results")
LOGS_DIR = os.path.join(RESULTS_DIR, "logs")
TRACES_DIR = os.path.join(RESULTS_DIR, "traces")
FIGURES_DIR = os.path.join(RESULTS_DIR, "figures")
BENCH_DIR = os.path.join(RESULTS_DIR, "benchmarks")
DUMP_PATH = os.path.join(RESULTS_DIR, "topology_discovered.json")

# --------------------------------------------------------------------------
# Profile 与流量参数
# --------------------------------------------------------------------------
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

_PROFILE_REQUIRED_KEYS = (
    "link_capacity_mbps",
    "flow_rate_mbps",
    "mean_duration_s",
    "mean_interarrival_s",
    "max_concurrent_flows",
)


def _validate_profile(name, profile):
    """校验一套 profile，返回错误信息列表（空列表表示合法）。"""
    errors = []
    missing = [k for k in _PROFILE_REQUIRED_KEYS if k not in profile]
    if missing:
        return ["profile %r 缺少键: %s" % (name, ", ".join(missing))]

    if not isinstance(profile["link_capacity_mbps"], (int, float)) or \
            profile["link_capacity_mbps"] <= 0:
        errors.append("profile %r: link_capacity_mbps 必须 > 0" % name)

    rate = profile["flow_rate_mbps"]
    if (not isinstance(rate, (tuple, list)) or len(rate) != 2 or
            not all(isinstance(x, (int, float)) for x in rate)):
        errors.append("profile %r: flow_rate_mbps 必须是 (min, max) 数值对" % name)
    elif not (0 < rate[0] <= rate[1]):
        errors.append("profile %r: flow_rate_mbps 必须满足 0 < min <= max" % name)

    for key in ("mean_duration_s", "mean_interarrival_s"):
        value = profile[key]
        if not isinstance(value, (int, float)) or value <= 0:
            errors.append("profile %r: %s 必须 > 0" % (name, key))

    max_flows = profile["max_concurrent_flows"]
    if not isinstance(max_flows, int) or isinstance(max_flows, bool) or max_flows <= 0:
        errors.append("profile %r: max_concurrent_flows 必须是正整数" % name)

    return errors


_PROFILE_ERRORS = []
for _name, _profile in PROFILES.items():
    _PROFILE_ERRORS.extend(_validate_profile(_name, _profile))
if _PROFILE_ERRORS:
    raise ValueError("config.PROFILES 非法: " + "; ".join(_PROFILE_ERRORS))
del _PROFILE_ERRORS


def get_profile(name=None):
    """返回指定 profile 的副本（含 ``name`` 字段）；非法名字抛 ``KeyError``。"""
    profile_name = DEFAULT_PROFILE if name is None else name
    if profile_name not in PROFILES:
        raise KeyError(
            "未知 profile %r，可选: %s" % (profile_name, ", ".join(PROFILE_NAMES)))
    profile = dict(PROFILES[profile_name])
    profile["name"] = profile_name
    profile["flow_rate_mbps"] = tuple(profile["flow_rate_mbps"])
    return profile


# 模块级常量 = 默认 profile（方便脚本直接 import config）
_ACTIVE_PROFILE = get_profile(DEFAULT_PROFILE)

BW_CAPACITY_MBPS = _ACTIVE_PROFILE["link_capacity_mbps"]
FLOW_RATE_MBPS = _ACTIVE_PROFILE["flow_rate_mbps"]
MAX_CONCURRENT_FLOWS = _ACTIVE_PROFILE["max_concurrent_flows"]
MEAN_DURATION_S = _ACTIVE_PROFILE["mean_duration_s"]
MEAN_INTERARRIVAL_S = _ACTIVE_PROFILE["mean_interarrival_s"]

# 兼容需求文档/口头约定里出现的短名，值与上面的 *_MBPS 完全一致。
BW_CAPACITY = BW_CAPACITY_MBPS
FLOW_RATE = FLOW_RATE_MBPS

SEED = 20261114

# --------------------------------------------------------------------------
# 拓扑（与 Project 2 的 4×4 网格保持一致）
# --------------------------------------------------------------------------
GRID_ROWS = 4
GRID_COLS = 4
SWITCH_COUNT = GRID_ROWS * GRID_COLS          # 16
SWITCH_PREFIX = "s"

# 主机 -> 所连交换机（Mininet 端口号在拓扑构建时动态确定，不写死）
HOST_POS = {
    "h1": (0, 0),                 # 左上  -> s1
    "h2": (0, GRID_COLS - 1),     # 右上  -> s4
    "h3": (GRID_ROWS - 1, 0),     # 左下  -> s13
    "h4": (GRID_ROWS - 1, GRID_COLS - 1),   # 右下 -> s16
}

HOST_ADDR = {
    "h1": ("10.0.0.1/24", "00:00:00:00:00:01"),
    "h2": ("10.0.0.2/24", "00:00:00:00:00:02"),
    "h3": ("10.0.0.3/24", "00:00:00:00:00:03"),
    "h4": ("10.0.0.4/24", "00:00:00:00:00:04"),
}

# 链路指标（TCLink）。loss 在 config/算法里是 0..1 的逻辑比例，
# 传给 TCLink 时要乘 100 变成百分比（100% 制）。
LINK_DELAY_MS = 2.0
LINK_LOSS_RATIO = 0.0
HOST_LINK_DELAY_MS = 2.0
HOST_LINK_LOSS_RATIO = 0.0

# --------------------------------------------------------------------------
# 采样与历史
# --------------------------------------------------------------------------
STATS_INTERVAL_S = 2.0
HISTORY_MAXLEN = 900              # 2s × 900 = 30 min
EWMA_ALPHA = 0.5

# --------------------------------------------------------------------------
# 算法参数（策略 C：剩余带宽加权 Dijkstra）
# --------------------------------------------------------------------------
HOP_PENALTY = 0.2                 # 每跳惩罚 β，抑制无意义的绕路
RESIDUAL_EPS = 0.01               # 剩余带宽比例下限，防止 1/0
OVERCOMMIT_PENALTY = 100.0        # 完全饱和/超卖边的有限代价，保证仍可路由
DEFAULT_STRATEGY = "spf"
STRATEGIES = ("spf", "mst", "custom")

# --------------------------------------------------------------------------
# 服务端口与超时
# --------------------------------------------------------------------------
API_HOST = "0.0.0.0"
API_PORT = 8080                   # Ryu REST
ENGINE_HOST = "127.0.0.1"
ENGINE_PORT = 8090                # 流量引擎控制端
ENGINE_BASE = "http://127.0.0.1:%d" % ENGINE_PORT

# Ryu -> 流量引擎的 HTTP 代理超时（秒）；必须短，避免卡住事件循环。
RYU_PROXY_TIMEOUT_S = 2.0

# --------------------------------------------------------------------------
# 流表
# --------------------------------------------------------------------------
RULE_PRIORITY_DATA = 200          # 每条真实数据流
RULE_PRIORITY_DEFAULT = 100       # 按目的 IP 的默认流（承载 iperf TCP 控制/ping）
COOKIE_DATA_BASE = 0x3B000000     # 数据流 cookie = base | flow_seq
COOKIE_DEFAULT_BASE = 0x3B100000  # 默认流 cookie = base | hash(dst_ip)
COOKIE_MASK = 0xFFFF0000          # 只删除本项目 cookie 的高 16 位

# 数据流 hard_timeout = 流时长 + 该余量；默认流不超时（0 = 永久）。
FLOW_HARD_TIMEOUT_EXTRA_S = 5.0
DEFAULT_FLOW_HARD_TIMEOUT_S = 0
DEFAULT_FLOW_IDLE_TIMEOUT_S = 0

# --------------------------------------------------------------------------
# iperf / 流量引擎
# --------------------------------------------------------------------------
IPERF_BIN = "/usr/bin/iperf"
IPERF_UDP_PORT_MIN = 5001
IPERF_UDP_PORT_MAX = 5999
IPERF_POLL_INTERVAL_S = 0.5       # Popen 回收轮询周期
IPERF_TERMINATE_TIMEOUT_S = 3.0   # terminate 后等多久再 kill
IPERF_STARTUP_GRACE_S = 0.2       # server 起来后再起 client 的余量

# 拓扑短暂抖动（LLDP 丢包导致 half-link）时，路由 503 的重试次数/间隔。
ROUTE_RETRY_ATTEMPTS = 5
ROUTE_RETRY_DELAY_S = 1.0

# trace 中同一到达时刻的流并行启动（burst 场景避免串行偏差）。
TRACE_LAUNCH_WORKERS = 8
