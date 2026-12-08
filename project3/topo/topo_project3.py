#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Project 3 基线拓扑：4×4 交换机网格 + 四角主机（TCLink 注入真实指标）。

结构（与 Project 2 的 ``topo_20nodes.py`` 保持一致）
---------------------------------------------------
       h1                        h2
        |                         |
    s1  -- s2  -- s3  -- s4      <- 第 1 行
    |     |     |     |
    s5  -- s6  -- s7  -- s8      <- 第 2 行
    |     |     |     |
    s9  -- s10 -- s11 -- s12     <- 第 3 行
    |     |     |     |
    s13 -- s14 -- s15 -- s16     <- 第 4 行
    |                   |
    h3                  h4

- 交换机：16 台（``s1..s16``，行优先编号）
- 交换机间链路：水平 4×3 + 垂直 3×4 = 24 条
- 主机：h1→s1、h2→s4、h3→s13、h4→s16，IP/MAC 与 P2 完全一致
- 所有链路都是 ``TCLink``，``bw/delay/loss`` 来自 ``topo/link_metrics.py``

用法
----
离线自检（**不需要 root，也不需要 Mininet**）::

    python3 topo/topo_project3.py --dump
    python3 topo/topo_project3.py --dump --profile large

接入 Mininet（root）::

    sudo mn --custom topo/topo_project3.py --topo project3 \
        --controller remote --link tc
"""

from __future__ import annotations

import argparse
import json
import os
import sys

def _locate_project_root():
    """定位项目根目录。

    ``mn --custom`` 用 ``exec`` 执行本文件，不会注入 ``__file__``。按以下
    顺序兜底，保证从任意当前目录启动都能 ``import config``：

    1. ``sys.argv`` 里的 ``--custom <path>`` / ``--custom=<path>``；
    2. 从当前目录向上找 ``config.py`` + ``topo/``；
    3. ``~/project3``（本项目固定位置）。
    """
    try:
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    except NameError:
        pass

    custom_path = None
    for index, arg in enumerate(sys.argv):
        if arg == "--custom" and index + 1 < len(sys.argv):
            custom_path = sys.argv[index + 1]
            break
        if arg.startswith("--custom="):
            custom_path = arg.split("=", 1)[1]
            break
    candidates = []
    if custom_path:
        candidates.append(os.path.dirname(os.path.dirname(
            os.path.abspath(custom_path))))
    candidates.append(os.path.abspath(os.getcwd()))
    candidates.append(os.path.expanduser("~/project3"))

    for start in candidates:
        here = start
        while True:
            if (os.path.isfile(os.path.join(here, "config.py"))
                    and os.path.isdir(os.path.join(here, "topo"))):
                return here
            parent = os.path.dirname(here)
            if parent == here:
                break
            here = parent
    return os.path.abspath(os.getcwd())


PROJECT_ROOT = _locate_project_root()
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config  # noqa: E402
from topo import link_metrics  # noqa: E402

try:  # --dump 不依赖 Mininet；只有真正建网时才需要
    from mininet.topo import Topo
    from mininet.link import TCLink
    MININET_AVAILABLE = True
    MININET_IMPORT_ERROR = None
except ImportError as exc:  # pragma: no cover - 仅在缺 Mininet 的环境触发
    MININET_AVAILABLE = False
    MININET_IMPORT_ERROR = exc
    TCLink = None

    class Topo(object):  # 占位基类，保证本文件在缺 Mininet 时仍可导入
        """Mininet 缺失时的占位类；``--dump`` 不会实例化它。"""


# --------------------------------------------------------------------------
# 纯数据层（--dump / 单测 / 控制器都能用，不依赖 root）
# --------------------------------------------------------------------------
def switch_name(row, col):
    """行优先编号：``(row, col) -> s(row*GRID_COLS + col + 1)``。"""
    return "%s%d" % (config.SWITCH_PREFIX, row * config.GRID_COLS + col + 1)


def all_switches():
    """按行优先顺序返回全部交换机名。"""
    return [switch_name(r, c)
            for r in range(config.GRID_ROWS)
            for c in range(config.GRID_COLS)]


def switch_links():
    """返回 24 条交换机间链路（无向，端点按自然序）。"""
    links = []
    for r in range(config.GRID_ROWS):
        for c in range(config.GRID_COLS - 1):
            links.append((switch_name(r, c), switch_name(r, c + 1)))
    for r in range(config.GRID_ROWS - 1):
        for c in range(config.GRID_COLS):
            links.append((switch_name(r, c), switch_name(r + 1, c)))
    return links


def host_links():
    """返回 4 条主机接入链路 ``[(host, switch), ...]``。"""
    return [(host, switch_name(row, col))
            for host, (row, col) in sorted(config.HOST_POS.items())]


def topology_summary(profile=None):
    """返回可 JSON 序列化的拓扑摘要与逐链路指标。"""
    prof = config.get_profile(profile)
    sw_links = []
    for a, b in switch_links():
        metric = link_metrics.link_metric(a, b, profile=prof["name"])
        sw_links.append({
            "a": metric["a"],
            "b": metric["b"],
            "key": metric["key"],
            "bw_mbps": metric["bw_mbps"],
            "delay_ms": metric["delay_ms"],
            "loss": metric["loss"],
            "tclink": metric["tclink"],
        })
    # 稳定排序，保证同一命令两次输出完全一致
    sw_links.sort(key=lambda item: (item["a"], item["b"]))

    host_link_list = []
    hosts_detail = {}
    for host, switch in host_links():
        metric = link_metrics.host_link_metric(host, switch, profile=prof["name"])
        host_link_list.append({
            "host": host,
            "switch": switch,
            "key": metric["key"],
            "bw_mbps": metric["bw_mbps"],
            "delay_ms": metric["delay_ms"],
            "loss": metric["loss"],
            "tclink": metric["tclink"],
        })
        ip, mac = config.HOST_ADDR[host]
        hosts_detail[host] = {"ip": ip, "mac": mac, "switch": switch}

    return {
        "profile": prof["name"],
        "switches": len(all_switches()),
        "switch_links": len(sw_links),
        "hosts": len(host_link_list),
        "host_links": len(host_link_list),
        "switch_node_list": all_switches(),
        "switch_link_list": sw_links,
        "host_link_list": host_link_list,
        "hosts_detail": hosts_detail,
    }


# --------------------------------------------------------------------------
# Mininet 拓扑
# --------------------------------------------------------------------------
# --------------------------------------------------------------------------
# 哑铃拓扑：中间两条核心路径，左右各一个接入交换机
# --------------------------------------------------------------------------
# 为什么需要它：4×4 网格在重载时先卡在主机接入链路，C 的绕路没有意义；
# 哑铃把跨侧流量集中到 s1-s3（主）与 s1-s2-s4-s3（备）两条路径，才能观察
# 剩余带宽加权是否真的削峰。
DUMBBELL_SWITCHES = ("s1", "s2", "s3", "s4")
DUMBBELL_LINKS = (
    ("s1", "s3"),   # 主核心
    ("s1", "s2"),
    ("s2", "s4"),
    ("s4", "s3"),   # 备核心（比主核心多两跳）
)
DUMBBELL_HOST_SWITCH = {
    "h1": "s1",
    "h2": "s1",
    "h3": "s3",
    "h4": "s3",
}


class Project3DumbbellTopo(Topo):
    """4 交换机哑铃：h1/h2 在左，h3/h4 在右，两条核心路径。"""

    def __init__(self, profile=None, **kwargs):
        self.profile = profile or config.DEFAULT_PROFILE
        super(Project3DumbbellTopo, self).__init__(**kwargs)

    def build(self):
        if not MININET_AVAILABLE:
            raise RuntimeError(
                "无法导入 Mininet：%s\n"
                "请用系统 Python 运行，或设置 "
                "PYTHONPATH=/usr/lib/python3/dist-packages" % (MININET_IMPORT_ERROR,))

        switches = {}
        for name in DUMBBELL_SWITCHES:
            switches[name] = self.addSwitch(name)

        for a, b in DUMBBELL_LINKS:
            kwargs = link_metrics.tclink_kwargs(a, b, profile=self.profile)
            self.addLink(switches[a], switches[b], cls=TCLink, **kwargs)

        for host, switch in DUMBBELL_HOST_SWITCH.items():
            ip, mac = config.HOST_ADDR[host]
            self.addHost(host, ip=ip, mac=mac)
            kwargs = link_metrics.host_link_metric(
                host, switch, profile=self.profile)["tclink"]
            self.addLink(host, switches[switch], cls=TCLink, **kwargs)


class Project3Topo(Topo):
    """4×4 网格 + 四角主机，所有链路使用 TCLink。"""

    def __init__(self, profile=None, **kwargs):
        self.profile = profile or config.DEFAULT_PROFILE
        super(Project3Topo, self).__init__(**kwargs)

    def build(self):
        if not MININET_AVAILABLE:
            raise RuntimeError(
                "无法导入 Mininet：%s\n"
                "请用系统 Python 运行，或设置 "
                "PYTHONPATH=/usr/lib/python3/dist-packages" % (MININET_IMPORT_ERROR,))

        switches = {}
        for name in all_switches():
            switches[name] = self.addSwitch(name)

        for a, b in switch_links():
            kwargs = link_metrics.tclink_kwargs(a, b, profile=self.profile)
            self.addLink(switches[a], switches[b], cls=TCLink, **kwargs)

        for host, switch in host_links():
            ip, mac = config.HOST_ADDR[host]
            self.addHost(host, ip=ip, mac=mac)
            kwargs = link_metrics.host_link_metric(
                host, switch, profile=self.profile)["tclink"]
            self.addLink(host, switches[switch], cls=TCLink, **kwargs)


# Mininet 通过这两个字典按名字加载：mn --custom ... --topo project3
topos = {
    "project3": (lambda: Project3Topo()),
    "project3_dumbbell": (lambda: Project3DumbbellTopo()),
}


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def _main(argv=None):
    parser = argparse.ArgumentParser(description="Project 3 基线拓扑")
    parser.add_argument("--dump", action="store_true",
                        help="离线打印拓扑摘要（JSON），不需要 root")
    parser.add_argument("--profile", default=config.DEFAULT_PROFILE,
                        choices=list(config.PROFILE_NAMES))
    args = parser.parse_args(argv)

    if args.dump:
        data = topology_summary(args.profile)
        print(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False))
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(_main())
