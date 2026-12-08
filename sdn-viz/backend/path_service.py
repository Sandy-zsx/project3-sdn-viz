#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""路径计算与通用流下发。

不依赖 Project 2 的控制器：BFS/DFS 直接在 spec 的交换机图上跑，端口解析
使用 /api/topology 的合并模型（Ryu 发现态优先），再通过 Ryu ofctl_rest
安装 eth_dst 业务流，因此支持任意主机名。

流规则与 P2 保持一致：
  cookie=0xD20D, priority=150, idle_timeout=30, match.eth_dst, OUTPUT:port
"""
import os
import time
from collections import deque

from backend import ryu_client
from backend.topology_service import TopologyError

FLOW_COOKIE = 0xD20D
# P3 默认目的流 priority=100；手工路径用 150 覆盖默认转发，
# 仍低于 P3 数据流 200（iperf UDP 的具体匹配优先级更高）。
FLOW_PRIORITY = 150
FLOW_IDLE_TIMEOUT = 30
COOKIE_MASK = 0xFFFFFFFFFFFFFFFF

DFS_MAX_STATES = int(os.environ.get("SDNV_PATH_DFS_MAX_STATES", "200000"))
DFS_TIME_LIMIT_S = float(os.environ.get("SDNV_PATH_DFS_TIME_LIMIT_S", "1.5"))


class PathError(Exception):
    def __init__(self, message, status=400, code="path_error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


# ------------------------------------------------------------------ 图
def build_switch_graph(spec):
    graph = {item["name"]: set() for item in spec["switches"]}
    switch_names = set(graph)
    for link in spec["links"]:
        a, b = link["a"], link["b"]
        if a in switch_names and b in switch_names:
            graph[a].add(b)
            graph[b].add(a)
    return {name: sorted(nbrs) for name, nbrs in graph.items()}


def host_switch(spec, host_name):
    for link in spec["links"]:
        if link["a"] == host_name:
            return link["b"]
        if link["b"] == host_name:
            return link["a"]
    return None


def _host_names(spec):
    return {host["name"] for host in spec["hosts"]}


def _validate_endpoints(spec, src, dst):
    hosts = _host_names(spec)
    if src not in hosts:
        raise PathError("未知源主机：%s" % src, 400, "unknown_host")
    if dst not in hosts:
        raise PathError("未知目的主机：%s" % dst, 400, "unknown_host")
    if src == dst:
        raise PathError("源和目的不能是同一台主机", 400, "same_host")


def _sw_path_to_full(spec, src, dst, switch_path):
    if switch_path is None:
        return None
    return [src] + list(switch_path) + [dst]


def _dpid_map(spec):
    return {item["name"]: item["dpid"] for item in spec["switches"]}


def _result(spec, src, dst, mode, switch_path, stats, source):
    full = _sw_path_to_full(spec, src, dst, switch_path)
    if full is None:
        raise PathError("源与目的之间没有路径", 404, "no_path")
    dpids = _dpid_map(spec)
    sw_path = [dpids[name] for name in switch_path]
    payload = {
        "ok": True,
        "src": src,
        "dst": dst,
        "mode": mode,
        "path": full,
        "sw_path": sw_path,
        "hops": len(full) - 1,
        "switch_hops": max(0, len(sw_path) - 1),
        "source": source,
        "best_len": len(full),
        "search_space": {
            "nodes": len(spec["switches"]),
            "edges": sum(1 for link in spec["links"]
                         if link["a"] in dpids and link["b"] in dpids),
        },
    }
    payload.update(stats)
    return payload


# ------------------------------------------------------------------ BFS
def bfs_path(graph, src, dst):
    if src == dst:
        return [src], {
            "visited_nodes_count": 1,
            "paths_enumerated": None,
            "elapsed_ms": 0.0,
            "completed": True,
            "stop_reason": "exhausted",
            "pruned_states": 0,
        }
    if src not in graph or dst not in graph:
        return None, {
            "visited_nodes_count": 0,
            "paths_enumerated": None,
            "elapsed_ms": 0.0,
            "completed": True,
            "stop_reason": "unreachable",
            "pruned_states": 0,
        }

    t0 = time.perf_counter()
    prev = {src: None}
    queue = deque([src])
    while queue:
        node = queue.popleft()
        if node == dst:
            break
        for nbr in graph[node]:
            if nbr not in prev:
                prev[nbr] = node
                queue.append(nbr)
    if dst not in prev:
        return None, {
            "visited_nodes_count": len(prev),
            "paths_enumerated": None,
            "elapsed_ms": (time.perf_counter() - t0) * 1000.0,
            "completed": True,
            "stop_reason": "unreachable",
            "pruned_states": 0,
        }
    path = []
    node = dst
    while node is not None:
        path.append(node)
        node = prev[node]
    path.reverse()
    return path, {
        "visited_nodes_count": len(prev),
        "paths_enumerated": None,
        "elapsed_ms": (time.perf_counter() - t0) * 1000.0,
        "completed": True,
        "stop_reason": "exhausted",
        "pruned_states": 0,
    }


# ------------------------------------------------------------------ DFS 最长
class _SearchLimit(Exception):
    pass


def dfs_longest_simple_path(graph, src, dst, max_states=None,
                            time_limit_s=None, prune=True):
    """DFS + 回溯求最长简单路径；预算耗尽时返回当前最优并标记未完成。"""
    t0 = time.perf_counter()
    stats = {
        "visited_nodes_count": 0,
        "paths_enumerated": 0,
        "elapsed_ms": 0.0,
        "completed": False,
        "stop_reason": "exhausted",
        "pruned_states": 0,
        "best_len": 0,
    }

    if src not in graph or dst not in graph:
        stats["completed"] = True
        stats["stop_reason"] = "unreachable"
        stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
        return None, stats
    if src == dst:
        stats.update({"completed": True, "best_len": 1,
                      "paths_enumerated": 1})
        return [src], stats

    best = None
    path = [src]
    visited = {src}
    n_nodes = len(graph)

    def check_limit():
        count = stats["visited_nodes_count"]
        if max_states is not None and count >= max_states:
            stats["stop_reason"] = "state_limit"
            raise _SearchLimit()
        if (time_limit_s is not None and count
                and (count & 0xFFF) == 0
                and (time.perf_counter() - t0) >= time_limit_s):
            stats["stop_reason"] = "time_limit"
            raise _SearchLimit()

    def reachable_from(node):
        seen = {node}
        queue = [node]
        while queue:
            cur = queue.pop()
            for nbr in graph.get(cur, ()):
                if nbr in visited or nbr in seen:
                    continue
                seen.add(nbr)
                queue.append(nbr)
        return seen

    def walk(node):
        nonlocal best
        stats["visited_nodes_count"] += 1
        check_limit()

        if node == dst:
            stats["paths_enumerated"] += 1
            if best is None or len(path) > len(best):
                best = list(path)
            return

        if prune and best is not None:
            best_len = len(best)
            if len(path) + (n_nodes - len(visited)) <= best_len:
                stats["pruned_states"] += 1
                return
            reachable = reachable_from(node)
            if dst not in reachable:
                stats["pruned_states"] += 1
                return
            if len(path) + len(reachable) - 1 <= best_len:
                stats["pruned_states"] += 1
                return

        for nbr in graph.get(node, ()):
            if nbr in visited:
                continue
            visited.add(nbr)
            path.append(nbr)
            walk(nbr)
            path.pop()
            visited.remove(nbr)

    try:
        walk(src)
        stats["completed"] = True
        stats["stop_reason"] = "exhausted"
    except _SearchLimit:
        stats["completed"] = False

    stats["best_len"] = len(best) if best else 0
    stats["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
    return best, stats


# ------------------------------------------------------------------ 计算
def compute_path(spec, src, dst, mode="bfs", max_states=None,
                 time_limit_s=None):
    _validate_endpoints(spec, src, dst)
    if mode not in ("bfs", "dfs"):
        raise PathError("mode 只能是 bfs 或 dfs", 400, "invalid_mode")

    graph = build_switch_graph(spec)
    src_sw = host_switch(spec, src)
    dst_sw = host_switch(spec, dst)
    if src_sw is None or dst_sw is None:
        raise PathError("主机没有接入交换机", 409, "host_unresolved")

    if mode == "bfs":
        switch_path, stats = bfs_path(graph, src_sw, dst_sw)
        source = "spec_bfs"
    else:
        if src_sw == dst_sw:
            switch_path, stats = [src_sw], {
                "visited_nodes_count": 1,
                "paths_enumerated": 1,
                "elapsed_ms": 0.0,
                "completed": True,
                "stop_reason": "exhausted",
                "pruned_states": 0,
                "best_len": 1,
            }
        else:
            switch_path, stats = dfs_longest_simple_path(
                graph, src_sw, dst_sw,
                max_states=DFS_MAX_STATES if max_states is None else max_states,
                time_limit_s=(DFS_TIME_LIMIT_S if time_limit_s is None
                              else time_limit_s),
            )
        source = "spec_dfs"

    return _result(spec, src, dst, mode, switch_path, stats, source)


# ------------------------------------------------------------------ 端口解析
def _link_index(snapshot):
    """(a,b) -> {"a": port_on_a, "b": port_on_b}，按无向键。"""
    index = {}
    for link in snapshot.get("links", []):
        a, b = link.get("a"), link.get("b")
        if not a or not b:
            continue
        index[(a, b)] = {"a": link.get("port_a"), "b": link.get("port_b")}
        index[(b, a)] = {"a": link.get("port_b"), "b": link.get("port_a")}
    return index


def _port_between(links, a, b):
    entry = links.get((a, b))
    if not entry or entry.get("a") is None:
        return None
    try:
        return int(entry["a"])
    except (TypeError, ValueError):
        return None


def resolve_attachment(spec, snapshot, host_name):
    """返回 (switch, port, mac, source)；优先 Ryu 发现到的接入位置。"""
    host = next((h for h in spec["hosts"] if h["name"] == host_name), None)
    if host is None:
        raise PathError("未知主机：%s" % host_name, 400, "unknown_host")
    mac = str(host.get("mac") or "").lower()
    if not mac:
        raise PathError("主机 %s 缺少 MAC" % host_name, 409, "host_unresolved")

    model = next((h for h in snapshot.get("hosts", [])
                  if h["name"] == host_name), None)
    if model is None:
        raise PathError("拓扑模型里没有主机 %s" % host_name,
                        409, "host_unresolved")

    spec_switch = host_switch(spec, host_name)
    if spec_switch is None:
        raise PathError("主机 %s 没有接入链路" % host_name,
                        409, "host_unresolved")

    if model.get("discovered"):
        actual_switch = model.get("discovered_switch")
        actual_port = model.get("discovered_port")
        if actual_switch and actual_port is not None:
            if actual_switch != spec_switch:
                raise PathError(
                    "主机 %s 实际接在 %s:%s，与拓扑配置 %s 不一致；"
                    "请先同步拓扑后再下发"
                    % (host_name, actual_switch, actual_port, spec_switch),
                    409, "host_attachment_mismatch")
            return actual_switch, int(actual_port), mac, "discovered"

    links = _link_index(snapshot)
    port = _port_between(links, spec_switch, host_name)
    if port is None:
        raise PathError("无法解析主机 %s 在 %s 上的端口"
                        % (host_name, spec_switch),
                        409, "host_port_unknown")
    return spec_switch, port, mac, "spec"


def _online_dpids():
    try:
        dpids = ryu_client.get_switches()
    except ryu_client.RyuError as exc:
        raise PathError(exc.message, exc.status, exc.code)
    return {int(dpid) for dpid in dpids}


# ------------------------------------------------------------------ 下发
def _install_one(dpid, mac, out_port):
    """先删旧 cookie+eth_dst 流，再装一条新的。"""
    match = {"eth_dst": mac}
    ryu_client.delete_flow(dpid, cookie=FLOW_COOKIE, match=match,
                           cookie_mask=COOKIE_MASK)
    ryu_client.add_flow(
        dpid, match=match,
        actions=[{"type": "OUTPUT", "port": int(out_port)}],
        priority=FLOW_PRIORITY, cookie=FLOW_COOKIE,
        idle_timeout=FLOW_IDLE_TIMEOUT,
    )


def _plan_installs(spec, snapshot, path, dst_mac):
    """沿路径给每台交换机的出口生成 (dpid, mac, out_port)。"""
    links = _link_index(snapshot)
    dpids = _dpid_map(spec)
    plan = []
    for i in range(len(path) - 1):
        node, nxt = path[i], path[i + 1]
        if node not in dpids:
            continue
        out_port = _port_between(links, node, nxt)
        if out_port is None:
            raise PathError("链路 %s → %s 的端口未知" % (node, nxt),
                            409, "port_unknown")
        plan.append((int(dpids[node]), dst_mac, out_port, node, nxt))
    return plan


def apply_path(spec, snapshot, src, dst, mode="bfs", bidirectional=False,
               max_states=None, time_limit_s=None):
    result = compute_path(spec, src, dst, mode=mode,
                          max_states=max_states, time_limit_s=time_limit_s)
    path = result["path"]

    src_info = resolve_attachment(spec, snapshot, src)
    dst_info = resolve_attachment(spec, snapshot, dst)

    online = _online_dpids()
    path_dpids = [int(dpid) for dpid in result["sw_path"]]
    offline = [dpid for dpid in path_dpids if dpid not in online]
    if offline:
        raise PathError("路径上的交换机不在线：%s" % offline,
                        409, "switch_offline")

    plans = [
        {"label": "forward", "mac": dst_info[2],
         "items": _plan_installs(spec, snapshot, path, dst_info[2])},
    ]
    if bidirectional:
        reverse_path = list(reversed(path))
        plans.append({
            "label": "reverse", "mac": src_info[2],
            "items": _plan_installs(spec, snapshot, reverse_path, src_info[2]),
        })

    installed = []
    errors = []
    for plan in plans:
        for dpid, mac, port, node, nxt in plan["items"]:
            try:
                _install_one(dpid, mac, port)
            except ryu_client.RyuError as exc:
                errors.append({"dpid": dpid, "code": exc.code,
                               "message": exc.message})
                continue
            installed.append({
                "direction": plan["label"], "dpid": dpid,
                "out_port": port, "via": nxt, "eth_dst": mac,
                "match": {"eth_dst": mac},
            })

    return {
        "ok": not errors,
        "partial": bool(errors and installed),
        "src": {"name": src, "mac": src_info[2], "switch": src_info[0],
                "port": src_info[1], "resolve_source": src_info[3]},
        "dst": {"name": dst, "mac": dst_info[2], "switch": dst_info[0],
                "port": dst_info[1], "resolve_source": dst_info[3]},
        "mode": mode,
        "bidirectional": bool(bidirectional),
        "path": path,
        "sw_path": result["sw_path"],
        "hops": result["hops"],
        "installed": installed,
        "flows_installed": len(installed),
        "errors": errors,
        "search": {
            "visited_nodes_count": result.get("visited_nodes_count"),
            "paths_enumerated": result.get("paths_enumerated"),
            "elapsed_ms": result.get("elapsed_ms"),
            "completed": result.get("completed"),
            "stop_reason": result.get("stop_reason"),
            "best_len": result.get("best_len"),
            "pruned_states": result.get("pruned_states"),
        },
        "flow_rule": {
            "priority": FLOW_PRIORITY,
            "cookie": hex(FLOW_COOKIE),
            "idle_timeout_s": FLOW_IDLE_TIMEOUT,
            "match": "eth_dst",
            "cookie_mask": hex(COOKIE_MASK),
        },
    }


def clear_paths(spec, snapshot, src=None, dst=None, bidirectional=True,
                scope="pair", switches=None):
    online = sorted(_online_dpids())
    if not online:
        raise PathError("没有在线的交换机", 503, "no_online_switches")

    if scope == "all":
        targets = online
        macs = []
    elif scope == "pair":
        if not src or not dst:
            raise PathError("scope=pair 需要 src 与 dst", 400,
                            "missing_params")
        _validate_endpoints(spec, src, dst)
        targets = online
        macs = [resolve_attachment(spec, snapshot, dst)[2]]
        if bidirectional:
            macs.append(resolve_attachment(spec, snapshot, src)[2])
    else:
        raise PathError("scope 只能是 pair 或 all", 400, "invalid_scope")

    if switches:
        wanted = {int(dpid) for dpid in switches}
        targets = [dpid for dpid in targets if dpid in wanted]

    requests_count = 0
    errors = []
    for dpid in targets:
        matches = [{"eth_dst": mac} for mac in macs] if macs else [None]
        for match in matches:
            try:
                ryu_client.delete_flow(dpid, cookie=FLOW_COOKIE, match=match,
                                       cookie_mask=COOKIE_MASK)
                requests_count += 1
            except ryu_client.RyuError as exc:
                errors.append({"dpid": dpid, "code": exc.code,
                               "message": exc.message})

    return {
        "ok": not errors,
        "partial": bool(errors and requests_count),
        "scope": scope,
        "switches": targets,
        "macs": macs,
        "delete_requests": requests_count,
        "errors": errors,
        "flow_rule": {
            "cookie": hex(FLOW_COOKIE),
            "cookie_mask": hex(COOKIE_MASK),
        },
    }


def topology_error_to_path(exc):
    if isinstance(exc, TopologyError):
        return PathError(exc.message, exc.status, exc.code)
    return exc
