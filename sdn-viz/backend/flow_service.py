#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""流表增量 → 有向链路速率。

判据与 mininet-topo-v2.html 保持一致：
  - 只认 byte_count 的增量，首轮只建立基线；
  - 平均帧长 < 50 B 视为 ARP，不参与拓扑高亮；
  - in_port 表示「端口邻居 → 本交换机」，OUTPUT:N 表示「本交换机 → 端口邻居」；
  - 只匹配 dl_dst 的业务流用 infer_host_ingress() 补源主机入向边。
"""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from backend import ryu_client

MAX_FETCH_WORKERS = 4
ARP_FRAME_BYTES = 50


class FlowError(Exception):
    def __init__(self, message, status=502, code="flow_error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def _match(flow):
    match = dict(flow.get("match") or {})
    if match.get("in_port") is None and flow.get("in_port") is not None:
        match["in_port"] = flow.get("in_port")
    return match


def _output_ports(actions):
    ports = []
    for action in actions or []:
        if isinstance(action, str):
            upper = action.upper()
            if upper.startswith("OUTPUT:"):
                try:
                    port = int(action.split(":", 1)[1])
                except ValueError:
                    continue
                if 0 <= port < 0xFFFF0000:
                    ports.append(port)
        elif isinstance(action, dict):
            action_type = str(action.get("type") or "").upper()
            if action_type == "OUTPUT":
                port = action.get("port", action.get("port_no"))
                try:
                    port = int(port)
                except (TypeError, ValueError):
                    continue
                if 0 <= port < 0xFFFF0000:
                    ports.append(port)
    return ports


def _flow_key(dpid, flow):
    return "%s|%s|%s|%s|%s" % (
        dpid,
        flow.get("table_id", 0),
        flow.get("priority", 0),
        flow.get("cookie", 0),
        json.dumps(_match(flow), sort_keys=True, ensure_ascii=False),
    )


def is_discovery_flow(match):
    eth_type = match.get("eth_type", match.get("dl_type"))
    try:
        if int(eth_type) == 0x88CC:
            return True
    except (TypeError, ValueError):
        pass
    dst = str(match.get("dl_dst", match.get("eth_dst", ""))).lower()
    return dst == "01:80:c2:00:00:0e"


def _normalize_flow_list(data, dpid):
    value = None
    if isinstance(data, dict):
        if str(dpid) in data:
            value = data[str(dpid)]
        elif dpid in data:
            value = data[dpid]
        elif data:
            value = data[next(iter(data))]
    if isinstance(value, dict):
        value = value.get("flow")
    return value if isinstance(value, list) else []


def _topology_index(spec):
    switch_by_name = {item["name"]: item for item in spec["switches"]}
    switch_names = set(switch_by_name)
    host_by_name = {item["name"]: item for item in spec["hosts"]}
    host_names = set(host_by_name)

    adj = {item["name"]: set() for item in spec["switches"]}
    port_peer = {}          # (dpid, port) -> 邻居节点名
    in_edge = {}            # "dpid:port" -> (from, to)
    out_edge = {}           # "dpid:port" -> (from, to)
    directed = []

    for link in spec["links"]:
        a, b = link["a"], link["b"]
        a_is_switch = a in switch_names
        b_is_switch = b in switch_names
        if a_is_switch:
            dpid_a = switch_by_name[a]["dpid"]
            port_peer[(dpid_a, link["port_a"])] = b
            in_edge["%d:%d" % (dpid_a, link["port_a"])] = (b, a)
            out_edge["%d:%d" % (dpid_a, link["port_a"])] = (a, b)
        if b_is_switch:
            dpid_b = switch_by_name[b]["dpid"]
            port_peer[(dpid_b, link["port_b"])] = a
            in_edge["%d:%d" % (dpid_b, link["port_b"])] = (a, b)
            out_edge["%d:%d" % (dpid_b, link["port_b"])] = (b, a)
        if a_is_switch and b_is_switch:
            adj[a].add(b)
            adj[b].add(a)
        directed.append({"link_id": "l:%s-%s" % tuple(sorted((a, b))),
                         "a": a, "b": b})

    hosts_by_dpid = {}
    host_by_mac = {}
    for item in spec["hosts"]:
        switch_name = None
        switch_port = None
        for link in spec["links"]:
            if link["a"] == item["name"] and link["b"] in switch_names:
                switch_name = link["b"]
                switch_port = link["port_b"]
                break
            if link["b"] == item["name"] and link["a"] in switch_names:
                switch_name = link["a"]
                switch_port = link["port_a"]
                break
        entry = {
            "name": item["name"],
            "mac": str(item.get("mac") or "").lower(),
            "switch": switch_name,
            "port": switch_port,
            "dpid": switch_by_name[switch_name]["dpid"] if switch_name else None,
        }
        host_by_mac[entry["mac"]] = entry
        if entry["dpid"] is not None:
            hosts_by_dpid.setdefault(entry["dpid"], []).append(entry)

    link_by_pair = {}
    for link in spec["links"]:
        link_by_pair[tuple(sorted((link["a"], link["b"])))] = link

    return {
        "switch_by_name": switch_by_name,
        "dpid_to_name": {item["dpid"]: name
                         for name, item in switch_by_name.items()},
        "switch_names": switch_names,
        "host_by_name": host_by_name,
        "host_names": host_names,
        "adj": adj,
        "port_peer": port_peer,
        "in_edge": in_edge,
        "out_edge": out_edge,
        "hosts_by_dpid": hosts_by_dpid,
        "host_by_mac": host_by_mac,
        "link_by_pair": link_by_pair,
    }


def _bump(rates, key, rate):
    if rate > rates.get(key, 0):
        rates[key] = rate


def _infer_host_ingress(index, flows_by_dst, rates,
                        forced_src=None, forced_dst=None):
    """inferHostIngress 的服务端移植（见 CLAUDE.md 坑点 8）。

    forced_src/forced_dst：单流 ping/UDP 时前端明确知道两端主机，直接
    点亮源主机接入链路，跳过猜测；PingAll 等不确定场景仍走原推断。
    """
    forced_src_entry = None
    forced_dst_mac = None
    if forced_src and forced_dst:
        src_spec = index["host_by_name"].get(forced_src)
        dst_spec = index["host_by_name"].get(forced_dst)
        if src_spec and dst_spec:
            forced_src_entry = index["host_by_mac"].get(
                str(src_spec.get("mac") or "").lower())
            forced_dst_mac = str(dst_spec.get("mac") or "").lower()
            if not forced_src_entry or not forced_dst_mac:
                forced_src_entry = None
                forced_dst_mac = None
    for mac, by_dpid in flows_by_dst.items():
        dst_host = index["host_by_mac"].get(mac)
        if not dst_host or dst_host["dpid"] is None:
            continue
        dst_dpid = dst_host["dpid"]
        if dst_dpid not in by_dpid:
            continue

        def rate_of(dpid):
            record = by_dpid.get(dpid)
            return record["rate"] if record else 0.0

        if forced_src_entry and mac == forced_dst_mac:
            # 单流测试：源主机已知，不再从路径中间猜。
            src_dpid = forced_src_entry.get("dpid")
            src_rate = rate_of(src_dpid) if src_dpid is not None else 0.0
            if src_rate <= 0:
                src_rate = max([rate_of(d) for d in by_dpid] or [0.0])
            if forced_src_entry.get("switch") and src_rate > 0:
                _bump(rates, (forced_src_entry["name"],
                              forced_src_entry["switch"]), src_rate)
            continue

        on_path = {dpid for dpid in by_dpid if dpid == dst_dpid or rate_of(dpid) > 0}
        distance = {dst_dpid: 0}
        queue = [dst_dpid]
        while queue:
            current = queue.pop(0)
            current_name = index["dpid_to_name"].get(current)
            for neighbor in index["adj"].get(current_name, ()):
                neighbor_dpid = index["switch_by_name"][neighbor]["dpid"]
                if neighbor_dpid not in on_path or neighbor_dpid in distance:
                    continue
                distance[neighbor_dpid] = distance[current] + 1
                queue.append(neighbor_dpid)

        def put_ingress(host, rate):
            if not host or host["switch"] is None:
                return
            if rate > 0:
                _bump(rates, (host["name"], host["switch"]), rate)

        dst_hosts = index["hosts_by_dpid"].get(dst_dpid, [])
        if len(dst_hosts) == 2:
            other = [h for h in dst_hosts if h is not dst_host][0]
            rate = rate_of(dst_dpid)
            if rate > 0:
                put_ingress(other, rate)
                continue

        # 活跃有向图：真实源交换机入度为 0
        outs = {}
        any_out = False
        for dpid in on_path:
            record = by_dpid.get(dpid)
            if not record:
                continue
            neighbors = set()
            for port in record["outs"]:
                edge = index["out_edge"].get("%d:%d" % (dpid, port))
                if not edge:
                    continue
                target = edge[1]
                if target not in index["switch_names"]:
                    continue
                target_dpid = index["switch_by_name"][target]["dpid"]
                if target_dpid in on_path:
                    neighbors.add(target_dpid)
            if neighbors:
                any_out = True
            outs[dpid] = neighbors
        indegree = {dpid: 0 for dpid in on_path}
        for neighbors in outs.values():
            for target in neighbors:
                indegree[target] = indegree.get(target, 0) + 1

        candidates = []
        for dpid, dist in distance.items():
            if dpid == dst_dpid:
                continue
            rate = rate_of(dpid)
            if rate <= 0:
                continue
            hosts = index["hosts_by_dpid"].get(dpid, [])
            if len(hosts) != 1 or hosts[0] is dst_host:
                continue
            candidates.append({"host": hosts[0], "rate": rate, "dist": dist,
                               "indeg": indegree.get(dpid, 0)})

        if any_out:
            pool = [c for c in candidates if c["indeg"] == 0]
            # 有活跃有向图但找不到入度为 0 的候选，通常说明本轮的源交换机
            # 抽样缺失（rate=0）。此时不要退回「距离最远」，否则会把路径中
            # 间、恰好接了一台主机的交换机（如 DFS 经过 h3 的 s13）误判成
            # 源，凭空点亮 h3-s13。宁可少亮源入向边，也不画错。
            if not pool:
                continue
        else:
            # 完全没有 OUTPUT 信息时才使用旧的「距离最远」判据。
            pool = candidates
        best = None
        for candidate in pool:
            if best is None:
                best = candidate
            elif candidate["dist"] > best["dist"]:
                best = candidate
            elif candidate["dist"] == best["dist"] and candidate["rate"] > best["rate"]:
                best = candidate
        if best:
            put_ingress(best["host"], best["rate"])


class FlowTracker:
    def __init__(self):
        self._lock = threading.Lock()
        self._prev = {}
        self._last_poll = None

    def poll(self, spec, forced_src=None, forced_dst=None):
        dpids = [item["dpid"] for item in spec["switches"]]
        results = {}
        failed = []
        with self._lock:
            with ThreadPoolExecutor(max_workers=MAX_FETCH_WORKERS) as pool:
                futures = {dpid: pool.submit(ryu_client.get_flow, dpid)
                           for dpid in dpids}
                for dpid, future in futures.items():
                    try:
                        results[dpid] = future.result(timeout=10)
                    except (ryu_client.RyuError, Exception) as exc:  # noqa: BLE001
                        failed.append({
                            "dpid": dpid,
                            "error": getattr(exc, "message", str(exc)),
                        })

            if not results and failed:
                raise FlowError("所有交换机流表拉取失败：%s"
                                % failed[0]["error"], 502, "flows_unavailable")

            now = time.monotonic()
            interval = 0.0
            if self._last_poll is not None:
                interval = min(10.0, max(0.2, now - self._last_poll))
            self._last_poll = now

            index = _topology_index(spec)
            dpid_to_name = {item["dpid"]: item["name"]
                            for item in spec["switches"]}
            rates = {}
            flows_by_dst = {}
            flow_rows = []
            next_prev = {}

            for dpid, data in results.items():
                for flow in _normalize_flow_list(data, dpid):
                    key = _flow_key(dpid, flow)
                    bytes_count = int(flow.get("byte_count") or 0)
                    packets_count = int(flow.get("packet_count") or 0)
                    before = self._prev.get(key)
                    delta = max(0, bytes_count - before[0]) if before else 0
                    delta_packets = max(0, packets_count - before[1]) if before else 0
                    next_prev[key] = (bytes_count, packets_count)

                    match = _match(flow)
                    in_port = match.get("in_port")
                    try:
                        in_port = int(in_port) if in_port is not None else None
                    except (TypeError, ValueError):
                        in_port = None
                    out_ports = _output_ports(flow.get("actions"))
                    rate = delta / interval if interval > 0 else 0.0
                    average_frame = delta / delta_packets if delta_packets > 0 else 0
                    is_arp = delta_packets > 0 and average_frame < ARP_FRAME_BYTES
                    is_active = not is_arp and rate > 0
                    discovery = is_discovery_flow(match)
                    switch_name = dpid_to_name.get(dpid)

                    if is_active and not discovery and switch_name:
                        if in_port is not None:
                            peer = index["port_peer"].get((dpid, in_port))
                            if peer:
                                _bump(rates, (peer, switch_name), rate)
                        for port in out_ports:
                            peer = index["port_peer"].get((dpid, port))
                            if peer:
                                _bump(rates, (switch_name, peer), rate)

                    dst_mac = str(match.get("dl_dst",
                                            match.get("eth_dst", ""))).lower()
                    if dst_mac and not discovery:
                        per_dpid = flows_by_dst.setdefault(dst_mac, {})
                        record = per_dpid.setdefault(dpid, {"rate": 0.0, "outs": set()})
                        record["rate"] = max(record["rate"], 0.0 if is_arp else rate)
                        if is_active:
                            record["outs"].update(out_ports)

                    flow_rows.append({
                        "dpid": dpid,
                        "switch": switch_name,
                        "table_id": flow.get("table_id", 0),
                        "priority": int(flow.get("priority") or 0),
                        "cookie": flow.get("cookie", 0),
                        "in_port": in_port,
                        "out_ports": out_ports,
                        "match": match,
                        "actions": flow.get("actions") or [],
                        "packets": packets_count,
                        "bytes": bytes_count,
                        "rate": rate,
                        "discovery": discovery,
                    })

            self._prev = next_prev
            _infer_host_ingress(index, flows_by_dst, rates,
                                forced_src=forced_src, forced_dst=forced_dst)

            directed = []
            by_link = {}
            for (source, target), rate in rates.items():
                link = index["link_by_pair"].get(tuple(sorted((source, target))))
                if not link:
                    continue
                link_id = "l:%s-%s" % tuple(sorted((link["a"], link["b"])))
                directed.append({
                    "link_id": link_id,
                    "from": source,
                    "to": target,
                    "rate": rate,
                })
                entry = by_link.setdefault(link_id, {"a_to_b": 0.0, "b_to_a": 0.0})
                if link["a"] == source:
                    entry["a_to_b"] = max(entry["a_to_b"], rate)
                else:
                    entry["b_to_a"] = max(entry["b_to_a"], rate)

            node_rates = {}
            for item in spec["switches"]:
                node_rates[item["name"]] = {"in": 0.0, "out": 0.0}
            for item in spec["hosts"]:
                node_rates[item["name"]] = {"in": 0.0, "out": 0.0}
            for (source, target), rate in rates.items():
                if source in node_rates:
                    node_rates[source]["out"] += rate
                if target in node_rates:
                    node_rates[target]["in"] += rate

            active_flows = [f for f in flow_rows
                            if not f["discovery"] and f["rate"] > 0]
            return {
                "ok": True,
                "ts": time.time(),
                "interval_s": round(interval, 3),
                "flows": flow_rows,
                "edges": directed,
                "rates_by_link": by_link,
                "node_rates": node_rates,
                "failed": failed,
                "summary": {
                    "n_flows": len(flow_rows),
                    "n_active_flows": len(active_flows),
                    "n_active_edges": len(directed),
                    "total_rate": sum(rates.values()),
                },
            }


_tracker = None
_tracker_lock = threading.Lock()


def get_tracker():
    global _tracker
    with _tracker_lock:
        if _tracker is None:
            _tracker = FlowTracker()
        return _tracker
