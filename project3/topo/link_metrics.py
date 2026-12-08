#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""链路指标的**单一真源**（容量 / 延迟 / 丢包）。

为什么需要这个文件
------------------
拓扑、控制器、路由算法、离线实验都要知道“一条链路有多大容量、多少延迟、
多少丢包”。如果各处各写一份，profile 切换后就会出现控制器按 10 Mbps 算、
Mininet 却按 50 Mbps 建链的错位。因此：

- 逻辑层统一用 **Mbps / ms / 丢包比例 0..1**；
- 传给 Mininet ``TCLink`` 时，丢包要换成 **百分比 0..100**，延迟换成 ``"2ms"``；
- 同一条无向链路 ``(a, b)`` 与 ``(b, a)`` 返回完全相同的指标字典。

用法::

    python3 topo/link_metrics.py --dump
    python3 topo/link_metrics.py --dump --profile large --a s1 --b s2
"""

from __future__ import annotations

import argparse
import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config  # noqa: E402  (必须在 sys.path 调整之后)


# --------------------------------------------------------------------------
# 基础换算
# --------------------------------------------------------------------------
def loss_ratio_to_percent(ratio):
    """逻辑丢包比例 0..1 -> TCLink 百分比 0..100。

    例：``0.001 -> 0.1``；``0.0 -> 0.0``；``1.0 -> 100.0``。
    """
    value = float(ratio)
    if not 0.0 <= value <= 1.0:
        raise ValueError("loss ratio 必须在 [0, 1] 内，收到 %r" % (ratio,))
    # 6 位小数足够表达 TCLink 的精度，同时避免 0.1 变成 0.10000000000000002
    return round(value * 100.0, 6)


def loss_percent_to_ratio(percent):
    """TCLink 百分比 0..100 -> 逻辑丢包比例 0..1。"""
    value = float(percent)
    if not 0.0 <= value <= 100.0:
        raise ValueError("loss percent 必须在 [0, 100] 内，收到 %r" % (percent,))
    return round(value / 100.0, 12)


def delay_to_tclink(delay_ms):
    """毫秒数 -> Mininet TCLink 接受的字符串（如 ``2.0 -> "2ms"``）。"""
    value = float(delay_ms)
    if value < 0:
        raise ValueError("delay_ms 不能为负，收到 %r" % (delay_ms,))
    text = ("%f" % value).rstrip("0").rstrip(".")
    return (text or "0") + "ms"


def _node_order(node):
    """自然排序键：s2 排在 s10 前面；非 sN/hN 名字退化为字符串序。"""
    text = str(node)
    if len(text) > 1 and text[0] in ("s", "h") and text[1:].isdigit():
        return text[0], int(text[1:])
    return text, 0


def link_key(a, b):
    """无向链路的规范键，保证 ``(a,b)`` 与 ``(b,a)`` 得到同一个值。"""
    return tuple(sorted((str(a), str(b)), key=_node_order))


# --------------------------------------------------------------------------
# 指标
# --------------------------------------------------------------------------
def link_metric(a, b, profile=None, capacity_mbps=None, delay_ms=None,
                loss_ratio=None):
    """返回一条无向链路的完整指标（正反方向完全相同）。

    参数
    ----
    a, b : str
        链路两端（交换机或主机名）。
    profile : str | None
        使用哪套 profile 的容量；``None`` 表示 ``config.DEFAULT_PROFILE``。
        显式传入 ``capacity_mbps`` 时优先使用显式值。
    capacity_mbps, delay_ms, loss_ratio :
        覆盖默认值，主要用于测试与实验。

    返回
    ----
    dict
        含逻辑值 ``bw_mbps/delay_ms/loss``、换算值 ``loss_percent``，
        以及可直接展开给 ``self.addLink(..., cls=TCLink, **tclink)`` 的
        ``tclink`` 子字典。
    """
    prof = config.get_profile(profile)
    key = link_key(a, b)

    if capacity_mbps is None:
        capacity_mbps = prof["link_capacity_mbps"]
    else:
        capacity_mbps = float(capacity_mbps)
        if capacity_mbps <= 0:
            raise ValueError("capacity_mbps 必须 > 0，收到 %r" % (capacity_mbps,))

    if delay_ms is None:
        delay_ms = config.LINK_DELAY_MS
    delay_ms = float(delay_ms)
    if delay_ms < 0:
        raise ValueError("delay_ms 不能为负，收到 %r" % (delay_ms,))

    if loss_ratio is None:
        loss_ratio = config.LINK_LOSS_RATIO
    loss_ratio = float(loss_ratio)
    loss_percent = loss_ratio_to_percent(loss_ratio)

    return {
        "a": key[0],
        "b": key[1],
        "key": "%s-%s" % key,
        "bw_mbps": capacity_mbps,
        "delay_ms": delay_ms,
        "loss": loss_ratio,
        "loss_percent": loss_percent,
        "tclink": {
            "bw": capacity_mbps,
            "delay": delay_to_tclink(delay_ms),
            "loss": loss_percent,
        },
    }


def tclink_kwargs(a, b, profile=None, capacity_mbps=None, delay_ms=None,
                  loss_ratio=None):
    """只返回 ``TCLink`` 需要的关键字，便于 ``addLink`` 直接展开。"""
    return link_metric(a, b, profile=profile, capacity_mbps=capacity_mbps,
                       delay_ms=delay_ms, loss_ratio=loss_ratio)["tclink"]


def host_link_metric(host, switch, profile=None):
    """主机接入链路指标；容量与交换机链路一致（便于观察单出口瓶颈）。"""
    return link_metric(host, switch, profile=profile,
                       delay_ms=config.HOST_LINK_DELAY_MS,
                       loss_ratio=config.HOST_LINK_LOSS_RATIO)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def _main(argv=None):
    parser = argparse.ArgumentParser(description="链路指标单一真源")
    parser.add_argument("--dump", action="store_true",
                        help="打印示例链路指标（正反方向应完全相同）")
    parser.add_argument("--profile", default=config.DEFAULT_PROFILE,
                        choices=list(config.PROFILE_NAMES))
    parser.add_argument("--a", default="s1", help="链路端点 A")
    parser.add_argument("--b", default="s2", help="链路端点 B")
    parser.add_argument("--loss", type=float, default=0.001,
                        help="逻辑丢包比例，用于验证百分比换算（默认 0.001）")
    args = parser.parse_args(argv)

    forward = link_metric(args.a, args.b, profile=args.profile,
                          loss_ratio=args.loss)
    backward = link_metric(args.b, args.a, profile=args.profile,
                           loss_ratio=args.loss)

    print("profile=%s  forward=%s  backward=%s"
          % (args.profile, forward["key"], backward["key"]))
    print("forward :", json.dumps(forward, sort_keys=True, ensure_ascii=False))
    print("backward:", json.dumps(backward, sort_keys=True, ensure_ascii=False))
    print("identical:", forward == backward)
    print("loss %.6g -> TCLink loss %.6g%%"
          % (args.loss, forward["loss_percent"]))
    return 0 if forward == backward else 1


if __name__ == "__main__":
    sys.exit(_main())
