#!/usr/bin/env python3
"""生成演示拓扑，放进 topology_specs/。

其中 ring/mesh/ladder 使用异构链路参数，让 Kruskal 的选边差异可观察；
custom_trap 使用全 10 Mbps 链路，专门演示 CUSTOM 的逐流贪心陷阱
（X 短路 / Y 绕路 / F2 的唯一出口被 F1 占走）。链路参数是人为设计但
完全真实可用的 Mininet spec；不附带任何历史采集或伪造运行数据。

已有同名文件不会被覆盖（O_EXCL 语义由写入方式保证）。
"""
import json
import math
import os
from pathlib import Path

from topology_spec import normalize_spec

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "topology_specs"


def link(a, b, bw, delay, loss=0.0):
    return {"a": a, "b": b, "bw": bw, "delay_ms": delay, "loss": loss}


def write_spec(name, switches, hosts, links, force=False):
    raw = {
        "version": 1,
        "name": name,
        "switches": switches,
        "hosts": hosts,
        "links": links,
    }
    spec = normalize_spec(raw)
    target = OUT / (name + ".json")
    if target.exists() and not force:
        print("skip existing:", target)
        return
    tmp = target.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(spec, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, target)
    print("wrote:", target)


def ring():
    switches = []
    hosts = []
    n = 8
    for i in range(n):
        angle = -math.pi / 2 + 2 * math.pi * i / n
        switches.append({
            "name": "s%d" % (i + 1),
            "x": round(420 + 250 * math.cos(angle), 1),
            "y": round(320 + 250 * math.sin(angle), 1),
        })
    host_on = {"h1": "s1", "h2": "s3", "h3": "s5", "h4": "s7"}
    for idx, (host, sw) in enumerate(host_on.items()):
        angle = -math.pi / 2 + 2 * math.pi * (int(sw[1:]) - 1) / n
        hosts.append({
            "name": host,
            "x": round(420 + 330 * math.cos(angle), 1),
            "y": round(320 + 330 * math.sin(angle), 1),
        })
    ring_links = [
        link("s1", "s2", 1000, 2),
        link("s2", "s3", 10, 20, 0.01),
        link("s3", "s4", 100, 5),
        link("s4", "s5", 1000, 10, 0.02),
        link("s5", "s6", 10, 2),
        link("s6", "s7", 100, 2),
        link("s7", "s8", 1000, 2),
        link("s8", "s1", 100, 20, 0.005),
        link("s1", "s5", 1000, 3),
    ]
    host_links = [link(host, sw, 1000, 1) for host, sw in host_on.items()]
    write_spec("demo_weighted_ring", switches, hosts, ring_links + host_links)


def mesh():
    switches = [
        {"name": "s1", "x": 140, "y": 150},
        {"name": "s2", "x": 400, "y": 90},
        {"name": "s3", "x": 660, "y": 150},
        {"name": "s4", "x": 700, "y": 420},
        {"name": "s5", "x": 400, "y": 520},
        {"name": "s6", "x": 140, "y": 420},
    ]
    hosts = [
        {"name": "h1", "x": 40, "y": 80},
        {"name": "h2", "x": 400, "y": 20},
        {"name": "h3", "x": 780, "y": 90},
        {"name": "h4", "x": 800, "y": 470},
    ]
    links = [
        # 便宜的两跳走廊
        link("s1", "s2", 1000, 2),
        link("s2", "s3", 1000, 2),
        link("s3", "s4", 1000, 2),
        # 中等代价的直连捷径：SPF 会走，Kruskal 建树时会被成环检查拒绝
        link("s1", "s3", 100, 2.4),
        # 昂贵的闭合/外围链路
        link("s4", "s1", 100, 20),
        link("s2", "s6", 100, 5),
        link("s5", "s6", 1000, 2),
        link("s6", "s1", 100, 5),
        link("s4", "s5", 1000, 2),
        link("s5", "s3", 100, 5),
    ]
    host_links = [
        link("h1", "s1", 1000, 1),
        link("h2", "s2", 1000, 1),
        link("h3", "s3", 1000, 1),
        link("h4", "s4", 1000, 1),
    ]
    write_spec("demo_weighted_mesh", switches, hosts, links + host_links)


def ladder():
    switches = []
    for i in range(4):
        switches.append({"name": "t%d" % (i + 1), "dpid": i + 1,
                         "x": 140 + 180 * i, "y": 160})
    for i in range(4):
        switches.append({"name": "b%d" % (i + 1), "dpid": i + 5,
                         "x": 140 + 180 * i, "y": 440})
    hosts = [
        {"name": "h1", "x": 40, "y": 100},
        {"name": "h2", "x": 720, "y": 100},
        {"name": "h3", "x": 40, "y": 500},
        {"name": "h4", "x": 720, "y": 500},
    ]
    links = []
    # 竖档：t1-b1 与 t3-b3 稍贵，t2-b2/t4-b4 便宜
    links.append(link("t1", "b1", 1000, 2))
    links.append(link("t2", "b2", 1000, 1))
    links.append(link("t3", "b3", 1000, 2))
    links.append(link("t4", "b4", 1000, 1))
    # 上轨：第一段比 t1-b1 贵（保证 SPF 先选 b1），后两段便宜；
    # 下轨整体便宜，供流 2 使用。
    links.append(link("t1", "t2", 1000, 3))
    links.append(link("t2", "t3", 100, 0.4))
    links.append(link("t3", "t4", 100, 0.4))
    for i in range(1, 4):
        links.append(link("b%d" % i, "b%d" % (i + 1), 100, 0.4))
    # 空载捷径：流 1 直走；占用后流 2 走 b1-b2-b3，流 3 走 t2-t3-t4
    links.append(link("t1", "b4", 1000, 3))
    host_links = [
        link("h1", "t1", 1000, 1),
        link("h2", "t4", 1000, 1),
        link("h3", "b1", 1000, 1),
        link("h4", "b4", 1000, 1),
    ]
    write_spec("demo_weighted_ladder", switches, hosts, links + host_links,
               force=True)


def custom_trap():
    """CUSTOM 贪心陷阱：X 短路 / Y 绕路，F2 的唯一出口 s4-s5。

    全部链路 10 Mbps，满足 P3 small profile 的静态预检。该拓扑只用于
    展示「逐流贪心把后续流的唯一通道占走」；局限分析数据由
    tools/build_custom_limitation_data.py 用 P3 真实算法离线推演。
    """
    switches = [
        {"name": "s1", "dpid": 1, "x": 140, "y": 120},
        {"name": "s2", "dpid": 2, "x": 300, "y": 60},
        {"name": "s6", "dpid": 6, "x": 460, "y": 120},
        {"name": "s3", "dpid": 3, "x": 140, "y": 280},
        {"name": "s4", "dpid": 4, "x": 300, "y": 280},
        {"name": "s5", "dpid": 5, "x": 460, "y": 280},
    ]
    hosts = [
        {"name": "h1", "x": 40, "y": 120},
        {"name": "h2", "x": 300, "y": 390},
        {"name": "h3", "x": 560, "y": 120},
        {"name": "h4", "x": 460, "y": 390},
    ]
    links = [
        # X：两段短路
        link("s1", "s2", 10, 2),
        link("s2", "s6", 10, 2),
        # Y：四段绕路
        link("s1", "s3", 10, 2),
        link("s3", "s4", 10, 2),
        link("s4", "s5", 10, 2),
        link("s5", "s6", 10, 2),
    ]
    host_links = [
        link("h1", "s1", 10, 2),
        link("h2", "s4", 10, 2),
        link("h3", "s6", 10, 2),
        link("h4", "s5", 10, 2),
    ]
    write_spec("demo_custom_trap", switches, hosts, links + host_links)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    ring()
    mesh()
    ladder()
    custom_trap()
