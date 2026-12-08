#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拓扑 spec 的校验与规范化。

这是编辑器草稿、AI 生成结果、Mininet 重建共用的唯一定义。
只依赖标准库，agent（root）与 Flask 都能直接 import。

用法：
    from topology_spec import normalize_spec, SpecError
    spec = normalize_spec(raw)      # 抛 SpecError（message 为中文可读错误）
"""
import hashlib
import ipaddress
import json
import re
from collections import deque

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,31}$")
MAC_RE = re.compile(r"^[0-9a-fA-F]{2}(:[0-9a-fA-F]{2}){5}$")
NAME_DIGITS_RE = re.compile(r"(\d+)$")

MAX_NODES = 64
MAX_LINKS = 256
MAX_PORT = 65535

DEFAULT_BW = 100.0        # Mbps
DEFAULT_DELAY = 2.0       # ms
DEFAULT_LOSS = 0.0        # 0-1


class SpecError(ValueError):
    """校验失败；args[0] 是可直接展示给用户的错误信息。"""


def _fail(errors):
    if errors:
        raise SpecError("；".join(errors))


def _as_int(value, label, errors, minimum=None, maximum=None):
    try:
        if isinstance(value, bool):
            raise ValueError
        number = int(value)
    except (TypeError, ValueError):
        errors.append("%s 必须是整数" % label)
        return None
    if minimum is not None and number < minimum:
        errors.append("%s 不能小于 %d" % (label, minimum))
    if maximum is not None and number > maximum:
        errors.append("%s 不能大于 %d" % (label, maximum))
    return number


def _as_float(value, label, errors, minimum=None, maximum=None):
    try:
        if isinstance(value, bool):
            raise ValueError
        number = float(value)
    except (TypeError, ValueError):
        errors.append("%s 必须是数字" % label)
        return None
    if minimum is not None and number < minimum:
        errors.append("%s 不能小于 %s" % (label, minimum))
    if maximum is not None and number > maximum:
        errors.append("%s 不能大于 %s" % (label, maximum))
    return number


def _unique_name(name, label, seen, errors):
    if not isinstance(name, str) or not NAME_RE.match(name):
        errors.append("%s %r 不合法（字母开头，仅字母/数字/下划线，≤32 字符）"
                      % (label, name))
        return None
    if name in seen:
        errors.append("节点名重复：%s" % name)
        return None
    seen.add(name)
    return name


def _auto_mac(index, used):
    while True:
        mac = "00:00:00:00:%02x:%02x" % ((index >> 8) & 0xFF, index & 0xFF)
        if mac not in used:
            used.add(mac)
            return mac
        index += 1


def _auto_ip(index, used):
    while True:
        ip = "10.0.0.%d/24" % index
        if ip not in used and index < 255:
            used.add(ip)
            return ip
        index += 1
        if index >= 255:
            return None


def normalize_spec(raw):
    """校验并返回规范化后的新 spec；非法时抛 SpecError。"""
    errors = []

    if not isinstance(raw, dict):
        raise SpecError("spec 必须是 JSON 对象")

    version = raw.get("version", 1)
    if version != 1:
        errors.append("不支持的 spec.version：%r（应为 1）" % (version,))

    name = raw.get("name", "topology")
    if not isinstance(name, str) or not name.strip():
        errors.append("spec.name 必须是非空字符串")
        name = "topology"
    else:
        name = name.strip()

    raw_switches = raw.get("switches")
    raw_hosts = raw.get("hosts")
    raw_links = raw.get("links")
    for key, value in (("switches", raw_switches), ("hosts", raw_hosts),
                       ("links", raw_links)):
        if not isinstance(value, list):
            errors.append("spec.%s 必须是数组" % key)
    if errors:
        _fail(errors)

    if not raw_switches:
        errors.append("至少需要 1 台交换机")
    if not raw_hosts:
        errors.append("至少需要 1 台主机")
    if len(raw_switches) + len(raw_hosts) > MAX_NODES:
        errors.append("节点数超过上限 %d" % MAX_NODES)
    if len(raw_links) > MAX_LINKS:
        errors.append("链路数超过上限 %d" % MAX_LINKS)

    node_names = set()
    switches = []
    dpids = set()
    for i, item in enumerate(raw_switches):
        label = "switches[%d]" % i
        if not isinstance(item, dict):
            errors.append("%s 必须是对象" % label)
            continue
        sw_name = _unique_name(item.get("name"), label + ".name", node_names, errors)
        dpid = item.get("dpid")
        if dpid is None and isinstance(sw_name, str):
            match = NAME_DIGITS_RE.search(sw_name)
            if match:
                dpid = int(match.group(1))
        dpid = _as_int(dpid, label + ".dpid", errors, 1)
        if dpid is not None:
            if dpid in dpids:
                errors.append("交换机 dpid 重复：%d" % dpid)
            dpids.add(dpid)
        switches.append({"name": sw_name, "dpid": dpid,
                         "x": item.get("x"), "y": item.get("y")})

    used_ips = set()
    used_macs = set()
    hosts = []
    for i, item in enumerate(raw_hosts):
        label = "hosts[%d]" % i
        if not isinstance(item, dict):
            errors.append("%s 必须是对象" % label)
            continue
        host_name = _unique_name(item.get("name"), label + ".name", node_names, errors)

        ip = item.get("ip")
        if ip in (None, ""):
            auto = _auto_ip(i + 1, used_ips)
            if auto is None:
                errors.append("%s 无法自动分配 IP" % label)
            ip = auto
        else:
            try:
                iface = ipaddress.ip_interface(str(ip))
                ip = "%s/%s" % (iface.ip, iface.network.prefixlen)
            except ValueError:
                errors.append("%s.ip 不合法（应形如 10.0.0.1/24）：%r"
                              % (label, ip))
                ip = None
            if ip is not None:
                if ip in used_ips:
                    errors.append("主机 IP 重复：%s" % ip)
                used_ips.add(ip)

        mac = item.get("mac")
        if mac in (None, ""):
            mac = _auto_mac(i + 1, used_macs)
        else:
            mac = str(mac).lower()
            if not MAC_RE.match(mac):
                errors.append("%s.mac 不合法（应形如 00:00:00:00:00:01）：%r"
                              % (label, mac))
            elif mac in used_macs:
                errors.append("主机 MAC 重复：%s" % mac)
            else:
                used_macs.add(mac)

        hosts.append({"name": host_name, "ip": ip, "mac": mac,
                      "x": item.get("x"), "y": item.get("y")})

    roles = {}
    for switch in switches:
        if switch["name"]:
            roles[switch["name"]] = "switch"
    for host in hosts:
        if host["name"]:
            roles[host["name"]] = "host"

    links = []
    seen_pairs = set()
    host_degree = {}
    for i, item in enumerate(raw_links):
        label = "links[%d]" % i
        if not isinstance(item, dict):
            errors.append("%s 必须是对象" % label)
            continue
        a = item.get("a")
        b = item.get("b")
        if a not in roles:
            errors.append("%s.a 不存在：%r" % (label, a))
            continue
        if b not in roles:
            errors.append("%s.b 不存在：%r" % (label, b))
            continue
        if a == b:
            errors.append("%s 不能连接节点自身：%s" % (label, a))
            continue
        if roles[a] == "host" and roles[b] == "host":
            errors.append("%s 主机之间不能直连：%s - %s" % (label, a, b))
            continue
        pair = tuple(sorted((a, b)))
        if pair in seen_pairs:
            errors.append("%s 重复链路：%s - %s" % (label, a, b))
            continue
        seen_pairs.add(pair)
        for node in (a, b):
            if roles[node] == "host":
                host_degree[node] = host_degree.get(node, 0) + 1

        bw = _as_float(item.get("bw", DEFAULT_BW), label + ".bw", errors, 1, 1000)
        delay = item.get("delay_ms", item.get("delay", DEFAULT_DELAY))
        delay = _as_float(delay, label + ".delay_ms", errors, 0, 1000)
        loss = _as_float(item.get("loss", DEFAULT_LOSS), label + ".loss", errors, 0, 1)

        port_a = item.get("port_a")
        port_b = item.get("port_b")
        if port_a is not None:
            port_a = _as_int(port_a, label + ".port_a", errors, 1, MAX_PORT)
        if port_b is not None:
            port_b = _as_int(port_b, label + ".port_b", errors, 1, MAX_PORT)

        links.append({"a": a, "b": b, "port_a": port_a, "port_b": port_b,
                      "bw": bw, "delay_ms": delay, "loss": loss})

    for host in hosts:
        degree = host_degree.get(host["name"], 0)
        if degree != 1:
            errors.append("主机 %s 必须且只能有一条链路（当前 %d 条）"
                          % (host["name"], degree))

    # 端口：先登记显式端口，再给缺省端按最小空闲端口补齐
    used_ports = {node: set() for node in roles}
    for link in links:
        for end in ("a", "b"):
            port_key = "port_" + end
            node = link[end]
            port = link[port_key]
            if port is None:
                continue
            if port in used_ports[node]:
                errors.append("%s 的端口 %d 被重复使用" % (node, port))
            used_ports[node].add(port)
    for link in links:
        for end in ("a", "b"):
            port_key = "port_" + end
            node = link[end]
            if link[port_key] is None:
                port = 1
                while port in used_ports[node]:
                    port += 1
                link[port_key] = port
                used_ports[node].add(port)

    _fail(errors)

    # 连通性：从第一台交换机出发，所有节点必须可达
    adjacency = {node: [] for node in roles}
    for link in links:
        adjacency[link["a"]].append(link["b"])
        adjacency[link["b"]].append(link["a"])
    start = switches[0]["name"]
    seen = {start}
    queue = deque([start])
    while queue:
        node = queue.popleft()
        for neighbor in adjacency[node]:
            if neighbor not in seen:
                seen.add(neighbor)
                queue.append(neighbor)
    if len(seen) != len(roles):
        missing = sorted(set(roles) - seen)
        raise SpecError("拓扑不连通，以下节点无法到达：%s" % ", ".join(missing))

    # 坐标：缺省时按网格排布
    _fill_positions(switches, hosts)

    return {
        "version": 1,
        "name": name,
        "switches": [{"name": s["name"], "dpid": s["dpid"],
                      "x": s["x"], "y": s["y"]} for s in switches],
        "hosts": [{"name": h["name"], "ip": h["ip"], "mac": h["mac"],
                   "x": h["x"], "y": h["y"]} for h in hosts],
        "links": links,
    }


def _fill_positions(switches, hosts):
    """给没有 x/y 的节点按网格补坐标；全部缺失时排成规则网格。"""
    nodes = switches + hosts
    missing = [node for node in nodes if node.get("x") is None or node.get("y") is None]
    if not missing:
        for node in nodes:
            node["x"] = float(node["x"])
            node["y"] = float(node["y"])
        return
    columns = max(1, int(len(nodes) ** 0.5 + 0.999))
    for index, node in enumerate(nodes):
        if node.get("x") is None:
            node["x"] = 80.0 + (index % columns) * 150.0
        else:
            node["x"] = float(node["x"])
        if node.get("y") is None:
            node["y"] = 80.0 + (index // columns) * 120.0
        else:
            node["y"] = float(node["y"])


def host_switch_map(spec):
    """host 名 -> (交换机名, 交换机侧端口, 主机侧端口)。"""
    result = {}
    host_names = {host["name"] for host in spec["hosts"]}
    for link in spec["links"]:
        if link["a"] in host_names:
            result[link["a"]] = (link["b"], link["port_b"], link["port_a"])
        elif link["b"] in host_names:
            result[link["b"]] = (link["a"], link["port_a"], link["port_b"])
    return result


def switch_switch_links(spec):
    """返回交换机之间的链路列表 [(a, b, port_a, port_b, bw, delay_ms, loss)]。"""
    host_names = {host["name"] for host in spec["hosts"]}
    result = []
    for link in spec["links"]:
        if link["a"] not in host_names and link["b"] not in host_names:
            result.append(link)
    return result


# P3 压测静态预检：主机命名/MAC 与 P3 config 一致，且所有链路 10 Mbps。
# 真实可用性还要在 agent 建网后做 h1↔h4 ping、P3 topology.ready、
# default_flows_installed 等 live 校验（T26）。
P3_REQUIRED_HOSTS = {
    "h1": "00:00:00:00:00:01",
    "h2": "00:00:00:00:00:02",
    "h3": "00:00:00:00:00:03",
    "h4": "00:00:00:00:00:04",
}
P3_LINK_BW_MBPS = 10.0
P3_BW_TOLERANCE = 0.01


def p3_static_check(spec):
    """返回 {capable, reason}；只做不接触 Mininet 的静态预检。"""
    hosts = {h["name"]: h for h in spec.get("hosts", [])}
    reasons = []
    for name, mac in P3_REQUIRED_HOSTS.items():
        host = hosts.get(name)
        if not host:
            reasons.append("缺少主机 %s" % name)
        elif str(host.get("mac", "")).lower() != mac:
            reasons.append("%s 的 MAC 需为 %s" % (name, mac))
    bad_bw = []
    for link in spec.get("links", []):
        try:
            bw = float(link.get("bw"))
        except (TypeError, ValueError):
            bw = None
        if bw is None or abs(bw - P3_LINK_BW_MBPS) > P3_BW_TOLERANCE:
            bad_bw.append("%s-%s" % (link.get("a"), link.get("b")))
    if bad_bw:
        reasons.append("存在非 %g Mbps 链路 %d 条（如 %s）"
                       % (P3_LINK_BW_MBPS, len(bad_bw), bad_bw[0]))
    return {
        "capable": not reasons,
        "reason": "；".join(reasons) if reasons else "满足 P3 静态预检",
    }


def topology_signature(spec):
    """拓扑内容签名：节点名/类型 + 无向链路端点/带宽，忽略坐标/端口/名称。

    与 static/data/p3_showcase 的 signature 算法一致，用于把本机压测采集
    匹配到展示页拓扑。调用方通常先 normalize_spec。
    """
    nodes = []
    for item in spec.get("switches") or []:
        nodes.append([str(item.get("name")), "switch"])
    for item in spec.get("hosts") or []:
        nodes.append([str(item.get("name")), "host"])
    nodes.sort()
    links = []
    for link in spec.get("links") or []:
        a = str(link.get("a"))
        b = str(link.get("b"))
        try:
            cap = round(float(link.get("bw")), 3)
        except (TypeError, ValueError):
            cap = None
        links.append([min(a, b), max(a, b), cap])
    links.sort()
    payload = {"nodes": nodes, "links": links}
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"),
                   ensure_ascii=False).encode()).hexdigest()
    return "sha256:" + digest
