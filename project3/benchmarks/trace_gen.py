#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""确定性流量 trace 生成器（M7-01）。

同一 ``seed`` + 参数生成完全相同的 JSON（不含时间戳），三种策略回放
同一份 trace，保证对比公平。

生成规则与引擎一致：
- 到达间隔 ~ Exp(mean_interarrival_s)；
- 持续时间 ~ Exp(mean_duration_s)；
- 速率 ~ U(flow_rate_min, flow_rate_max)；
- 源/目的从 h1..h4 中随机取两台不同主机。

用法::

    python3 benchmarks/trace_gen.py --gen-trace --seed 20261114
    python3 benchmarks/trace_gen.py --gen-trace --seed 20261114 --flows 40 \
        --out results/traces/trace_20261114_40.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config  # noqa: E402


def generate_trace(seed=None, profile=None, n_flows=30, rate_bounds=None):
    """返回可直接 JSON 序列化的 trace 字典（确定性）。

    ``rate_bounds`` 用于轻载场景（例如 ``(1, 4)``）：默认使用 profile 的
    速率范围。它只影响本 trace 的每条流速率，不修改全局 profile。
    """
    seed = config.SEED if seed is None else int(seed)
    prof = config.get_profile(profile)
    if rate_bounds is None:
        low, high = prof["flow_rate_mbps"]
    else:
        low, high = float(rate_bounds[0]), float(rate_bounds[1])
        if not (0 < low <= high):
            raise ValueError("rate_bounds 必须满足 0 < min <= max")
    rng = random.Random(seed)
    hosts = sorted(config.HOST_ADDR)
    flows = []
    current = 0.0
    for index in range(int(n_flows)):
        current += rng.expovariate(1.0 / prof["mean_interarrival_s"])
        src, dst = rng.sample(hosts, 2)
        rate = rng.uniform(low, high)
        duration = rng.expovariate(1.0 / prof["mean_duration_s"])
        flows.append({
            "id": "tr%05d" % (index + 1),
            "t": round(current, 3),
            "src": src,
            "dst": dst,
            "rate_mbps": round(rate, 3),
            "duration_s": round(duration, 3),
        })
    trace = {
        "seed": seed,
        "profile": prof["name"],
        "flows": flows,
    }
    if rate_bounds is not None:
        trace["rate_bounds_mbps"] = [low, high]
    return trace


DUMBBELL_FLOWS = (
    ("h1", "h3"),
    ("h2", "h4"),
    ("h1", "h4"),
    ("h2", "h3"),
    ("h1", "h3"),
)


def generate_dumbbell_trace(seed=None, rate_mbps=2.0, duration_s=20.0):
    """哑铃拓扑专用：5 条跨侧流同时到达，速率固定、时长固定。

    这不是 Poisson 在线场景，而是受控对比：让所有流都争用 s1-s3 主核心，
    观察 C 是否把一部分流分到 s1-s2-s4-s3 备核心。5×2Mbps 总需求
    10Mbps，理论上 SPF 把主核心打到 100%，C 可均衡到约 60%。
    """
    seed = config.SEED if seed is None else int(seed)
    flows = []
    for index, (src, dst) in enumerate(DUMBBELL_FLOWS):
        flows.append({
            "id": "db%05d" % (index + 1),
            "t": 0.0,
            "src": src,
            "dst": dst,
            "rate_mbps": float(rate_mbps),
            "duration_s": float(duration_s),
        })
    return {
        "seed": seed,
        "profile": "small",
        "scenario": "dumbbell",
        "flows": flows,
    }


def generate_single_sink_trace(seed=None, profile=None, n_flows=30,
                               rate_bounds=None):
    """M9 单出口：所有流目的固定 h4，源在 h1/h2/h3 中随机。"""
    seed = config.SEED if seed is None else int(seed)
    prof = config.get_profile(profile)
    low, high = (prof["flow_rate_mbps"] if rate_bounds is None
                 else rate_bounds)
    rng = random.Random(seed + 9001)
    sources = ["h1", "h2", "h3"]
    flows = []
    current = 0.0
    for index in range(int(n_flows)):
        current += rng.expovariate(1.0 / prof["mean_interarrival_s"])
        flows.append({
            "id": "snk%05d" % (index + 1),
            "t": round(current, 3),
            "src": rng.choice(sources),
            "dst": "h4",
            "rate_mbps": round(rng.uniform(low, high), 3),
            "duration_s": round(
                rng.expovariate(1.0 / prof["mean_duration_s"]), 3),
        })
    return {"seed": seed, "profile": prof["name"],
            "scenario": "single_sink", "flows": flows}


def generate_burst_trace(seed=None, profile=None, n_flows=20,
                         rate_bounds=None, duration_s=None):
    """M9 突发：所有流 t=0 同时到达，源/目的随机不同主机。"""
    seed = config.SEED if seed is None else int(seed)
    prof = config.get_profile(profile)
    low, high = (prof["flow_rate_mbps"] if rate_bounds is None
                 else rate_bounds)
    rng = random.Random(seed + 7001)
    hosts = sorted(config.HOST_ADDR)
    flows = []
    for index in range(int(n_flows)):
        src, dst = rng.sample(hosts, 2)
        flows.append({
            "id": "bst%05d" % (index + 1),
            "t": 0.0,
            "src": src,
            "dst": dst,
            "rate_mbps": round(rng.uniform(low, high), 3),
            "duration_s": (round(float(duration_s), 3)
                           if duration_s is not None
                           else round(rng.expovariate(
                               1.0 / prof["mean_duration_s"]), 3)),
        })
    return {"seed": seed, "profile": prof["name"],
            "scenario": "burst", "flows": flows}


def trace_bytes(trace):
    return (json.dumps(trace, ensure_ascii=False, sort_keys=True,
                       indent=2) + "\n").encode("utf-8")


def trace_hash(trace):
    return hashlib.sha256(trace_bytes(trace)).hexdigest()


def write_trace(trace, path):
    """原子写 trace（tmp + os.replace）。"""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as handle:
        handle.write(trace_bytes(trace))
    os.replace(tmp, path)
    return trace_hash(trace)


def load_trace(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def trace_duration(trace):
    """最后一条流结束的相对时间（秒）。"""
    return max((float(flow["t"]) + float(flow["duration_s"])
                for flow in trace.get("flows", [])), default=0.0)


def _main(argv=None):
    parser = argparse.ArgumentParser(description="确定性流量 trace 生成器")
    parser.add_argument("--gen-trace", action="store_true",
                        help="生成 trace（必须显式指定）")
    parser.add_argument("--seed", type=int, default=config.SEED)
    parser.add_argument("--profile", default=config.DEFAULT_PROFILE,
                        choices=list(config.PROFILE_NAMES))
    parser.add_argument("--scenario", default="poisson",
                        choices=("poisson", "dumbbell", "single_sink",
                                 "burst"),
                        help="dumbbell/single_sink/burst 为受控场景")
    parser.add_argument("--flows", type=int, default=30)
    parser.add_argument("--duration", type=float, default=None,
                        help="burst 场景固定每条流时长；缺省用负指数")
    parser.add_argument("--rate-min", type=float, default=None,
                        help="覆盖 profile 的最小速率（轻载场景）")
    parser.add_argument("--rate-max", type=float, default=None,
                        help="覆盖 profile 的最大速率（轻载场景）")
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    if not args.gen_trace:
        parser.print_help()
        return 2
    if args.flows <= 0:
        print("--flows 必须为正整数", file=sys.stderr)
        return 2

    rate_bounds = None
    if args.rate_min is not None or args.rate_max is not None:
        if args.rate_min is None or args.rate_max is None:
            print("--rate-min 与 --rate-max 必须同时提供", file=sys.stderr)
            return 2
        rate_bounds = (args.rate_min, args.rate_max)
    try:
        if args.scenario == "dumbbell":
            trace = generate_dumbbell_trace(args.seed)
        elif args.scenario == "single_sink":
            trace = generate_single_sink_trace(
                args.seed, args.profile, args.flows,
                rate_bounds=rate_bounds)
        elif args.scenario == "burst":
            trace = generate_burst_trace(
                args.seed, args.profile, args.flows,
                rate_bounds=rate_bounds, duration_s=args.duration)
        else:
            trace = generate_trace(args.seed, args.profile, args.flows,
                                   rate_bounds=rate_bounds)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.scenario == "dumbbell":
        default_name = "trace_dumbbell_%d.json" % args.seed
    elif args.scenario == "single_sink":
        default_name = "trace_single_sink_%d.json" % args.seed
    elif args.scenario == "burst":
        default_name = "trace_burst_%d.json" % args.seed
    else:
        default_name = "trace_%d.json" % args.seed
    path = args.out or os.path.join(config.TRACES_DIR, default_name)
    digest = write_trace(trace, path)
    print("trace: %s" % path)
    print("flows: %d, duration: %.2fs"
          % (len(trace["flows"]), trace_duration(trace)))
    print("sha256: %s" % digest)
    return 0


if __name__ == "__main__":
    sys.exit(_main())
