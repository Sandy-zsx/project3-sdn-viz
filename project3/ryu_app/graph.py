# -*- coding: utf-8 -*-
"""带容量与负载的链路图模型（M2-01）。

图是无向拓扑、双向计量的：

- 一条物理链路只有一个 :class:`Link` 对象，``graph.link(u, v)`` 与
  ``graph.link(v, u)`` 返回同一个对象；
- 负载按方向记录：``measured_mbps(u, v)`` 是 u→v 的实测速率，
  ``reserved_mbps(u, v)`` 是已路由但尚未测到的预留带宽；
- 路由使用 ``effective_mbps = max(measured, reserved)``，避免“刚下发还没
  统计到”时把同一段容量重复分配；
- 主机接入链路也是普通链路，``kind="host"``，会进入最短路计算，但 MST
  只使用交换机间链路（主机是叶子，不能作为转接点）。

节点约定：交换机是整数 dpid（1..N），主机是字符串 ``"h1"``。混合类型不
能直接比较，所有排序统一走 :func:`node_sort_key`，保证破平局可复现。

复杂度：建图 O(V+E)；单条链路读写 O(1)。
"""

from __future__ import annotations

import math

import config

SWITCH_PREFIX = config.SWITCH_PREFIX


def node_sort_key(node):
    """跨 int/str 的确定性排序键：交换机在前，主机在后。"""
    if isinstance(node, int):
        return (0, node, "")
    return (1, 0, str(node))


def display_node(node):
    """REST/日志里的节点名：``1 -> "s1"``，主机原样。"""
    if isinstance(node, int):
        return "%s%d" % (SWITCH_PREFIX, node)
    return str(node)


def normalize_node(token):
    """``"s3"`` / ``3`` -> 3；``"h1"`` -> ``"h1"``。"""
    if isinstance(token, bool):
        raise ValueError("非法节点：%r" % (token,))
    if isinstance(token, int):
        return token
    text = str(token).strip()
    lowered = text.lower()
    if lowered.startswith(SWITCH_PREFIX) and lowered[1:].isdigit():
        return int(lowered[1:])
    if text.isdigit():
        return int(text)
    return text


def switch_id(token):
    """只接受交换机节点；主机名/非法值抛 ValueError。"""
    node = normalize_node(token)
    if not isinstance(node, int):
        raise ValueError("不是交换机节点：%r" % (token,))
    return node


class Link(object):
    """一条无向物理链路，带双向 measured/reserved 负载。"""

    __slots__ = ("a", "b", "capacity_mbps", "weight", "kind",
                 "delay_ms", "loss", "_measured", "_reserved")

    def __init__(self, a, b, capacity_mbps=None, weight=1.0,
                 kind="switch", delay_ms=0.0, loss=0.0):
        a = normalize_node(a)
        b = normalize_node(b)
        if a == b:
            raise ValueError("自环链路不合法：%r" % (a,))
        if node_sort_key(a) <= node_sort_key(b):
            self.a, self.b = a, b
        else:
            self.a, self.b = b, a
        self.capacity_mbps = float(
            config.BW_CAPACITY_MBPS if capacity_mbps is None
            else capacity_mbps)
        if self.capacity_mbps <= 0:
            raise ValueError("链路容量必须为正：%r" % (capacity_mbps,))
        self.weight = float(weight)
        self.kind = str(kind)
        self.delay_ms = float(delay_ms)
        self.loss = float(loss)
        self._measured = {self.a: 0.0, self.b: 0.0}
        self._reserved = {self.a: 0.0, self.b: 0.0}

    # ---------------------------------------------------------- 基本属性
    def endpoints(self):
        return self.a, self.b

    def other(self, node):
        node = normalize_node(node)
        if node == self.a:
            return self.b
        if node == self.b:
            return self.a
        raise KeyError("%r 不在链路 %r-%r 上" % (node, self.a, self.b))

    def contains(self, u, v):
        u, v = normalize_node(u), normalize_node(v)
        return {u, v} == {self.a, self.b} and u != v

    def key(self):
        return self.a, self.b

    def _check_direction(self, src, dst):
        src, dst = normalize_node(src), normalize_node(dst)
        if not self.contains(src, dst):
            raise KeyError("%r->%r 不是链路 %r-%r 的方向"
                           % (src, dst, self.a, self.b))
        return src, dst

    # ---------------------------------------------------------- 负载
    def measured_mbps(self, src, dst):
        src, dst = self._check_direction(src, dst)
        return self._measured[src]

    def reserved_mbps(self, src, dst):
        src, dst = self._check_direction(src, dst)
        return self._reserved[src]

    def set_measured(self, src, dst, mbps):
        src, dst = self._check_direction(src, dst)
        self._measured[src] = max(0.0, float(mbps))

    def set_reserved(self, src, dst, mbps):
        src, dst = self._check_direction(src, dst)
        self._reserved[src] = max(0.0, float(mbps))

    def add_reserved(self, src, dst, mbps):
        src, dst = self._check_direction(src, dst)
        self._reserved[src] = max(0.0, self._reserved[src] + float(mbps))

    def release_reserved(self, src, dst, mbps):
        src, dst = self._check_direction(src, dst)
        self._reserved[src] = max(0.0, self._reserved[src] - float(mbps))

    def effective_mbps(self, src, dst):
        """路由负载：实测与预留取大，避免重复分配同一份容量。"""
        src, dst = self._check_direction(src, dst)
        return max(self._measured[src], self._reserved[src])

    def utilization(self, src, dst):
        """方向利用率，可 >1（允许超卖，报告里必须保留）。"""
        return self.effective_mbps(src, dst) / self.capacity_mbps

    def residual_ratio(self, src, dst, demand_mbps=0.0):
        """加入新流后的剩余带宽比例，可 <=0。"""
        load = self.effective_mbps(src, dst) + max(0.0, float(demand_mbps))
        return 1.0 - load / self.capacity_mbps

    def to_dict(self, src=None, dst=None):
        src = self.a if src is None else normalize_node(src)
        dst = self.other(src) if dst is None else normalize_node(dst)
        return {
            "src": display_node(src),
            "dst": display_node(dst),
            "capacity_mbps": self.capacity_mbps,
            "weight": self.weight,
            "kind": self.kind,
            "measured_mbps": self.measured_mbps(src, dst),
            "reserved_mbps": self.reserved_mbps(src, dst),
            "effective_mbps": self.effective_mbps(src, dst),
            "utilization": self.utilization(src, dst),
            "delay_ms": self.delay_ms,
            "loss": self.loss,
        }

    def __repr__(self):
        return ("Link(%s-%s, cap=%.2f, kind=%s)"
                % (display_node(self.a), display_node(self.b),
                   self.capacity_mbps, self.kind))


class NetworkGraph(object):
    """无向拓扑 + 双向负载。

    ``version`` 只在结构/静态权重变化时递增；实测/预留负载变化不递增，
    因此 MST 缓存不会被每 2 秒的端口统计无谓刷新。
    """

    def __init__(self, capacity_mbps=None):
        self.default_capacity_mbps = float(
            config.BW_CAPACITY_MBPS if capacity_mbps is None
            else capacity_mbps)
        self._adj = {}
        self.version = 0

    # ---------------------------------------------------------- 结构
    def add_node(self, node):
        node = normalize_node(node)
        self._adj.setdefault(node, {})
        return node

    def add_link(self, u, v, capacity_mbps=None, weight=1.0,
                 kind="switch", delay_ms=0.0, loss=0.0):
        u, v = normalize_node(u), normalize_node(v)
        if u == v:
            raise ValueError("自环链路不合法：%r" % (u,))
        self.add_node(u)
        self.add_node(v)
        existing = self._adj[u].get(v)
        if existing is not None:
            if capacity_mbps is not None:
                existing.capacity_mbps = float(capacity_mbps)
            if weight is not None:
                existing.weight = float(weight)
            if kind:
                existing.kind = str(kind)
            self.version += 1
            return existing
        link = Link(u, v, capacity_mbps=(
            self.default_capacity_mbps if capacity_mbps is None
            else capacity_mbps),
            weight=weight, kind=kind, delay_ms=delay_ms, loss=loss)
        self._adj[u][v] = link
        self._adj[v][u] = link
        self.version += 1
        return link

    def remove_link(self, u, v):
        u, v = normalize_node(u), normalize_node(v)
        link = self._adj.get(u, {}).pop(v, None)
        if link is None:
            return False
        self._adj.get(v, {}).pop(u, None)
        self.version += 1
        return True

    def link(self, u, v):
        return self._adj.get(normalize_node(u), {}).get(normalize_node(v))

    def has_link(self, u, v):
        return self.link(u, v) is not None

    def has_node(self, node):
        return normalize_node(node) in self._adj

    def neighbors(self, node):
        """按 node_sort_key 排序，保证 Dijkstra 破平局可复现。"""
        node = normalize_node(node)
        return tuple(sorted(self._adj.get(node, {}),
                            key=node_sort_key))

    def nodes(self):
        return tuple(sorted(self._adj, key=node_sort_key))

    def edges(self):
        """每条无向链路只返回一次，按端点排序。"""
        result = []
        for u in self.nodes():
            for v in self.neighbors(u):
                if node_sort_key(u) <= node_sort_key(v):
                    result.append(self._adj[u][v])
        return result

    def directed_edges(self):
        for u in self.nodes():
            for v in self.neighbors(u):
                yield u, v, self._adj[u][v]

    def switch_links(self):
        return [link for link in self.edges() if link.kind == "switch"]

    def host_links(self):
        return [link for link in self.edges() if link.kind == "host"]

    def switch_nodes(self):
        return tuple(node for node in self.nodes()
                     if isinstance(node, int))

    # ---------------------------------------------------------- 负载
    def set_measured(self, u, v, mbps):
        self._require_link(u, v).set_measured(u, v, mbps)

    def set_reserved(self, u, v, mbps):
        self._require_link(u, v).set_reserved(u, v, mbps)

    def add_reserved(self, u, v, mbps):
        self._require_link(u, v).add_reserved(u, v, mbps)

    def release_reserved(self, u, v, mbps):
        self._require_link(u, v).release_reserved(u, v, mbps)

    def effective_mbps(self, u, v):
        return self._require_link(u, v).effective_mbps(u, v)

    def utilization(self, u, v):
        return self._require_link(u, v).utilization(u, v)

    def clear_loads(self):
        for link in self.edges():
            for node in (link.a, link.b):
                link._measured[node] = 0.0
                link._reserved[node] = 0.0

    def max_utilization(self, kind=None):
        values = [link.utilization(u, v)
                  for u, v, link in self.directed_edges()
                  if kind is None or link.kind == kind]
        return max(values) if values else 0.0

    def avg_utilization(self, kind=None):
        values = [link.utilization(u, v)
                  for u, v, link in self.directed_edges()
                  if kind is None or link.kind == kind]
        if not values:
            return 0.0
        return math.fsum(values) / len(values)

    def _require_link(self, u, v):
        link = self.link(u, v)
        if link is None:
            raise KeyError("链路不存在：%r-%r" % (u, v))
        return link

    # ---------------------------------------------------------- 快照
    @classmethod
    def from_topology(cls, snapshot, profile=None):
        """从 ``/api/topology`` 统一快照建图。

        只读 ``nodes/links/hosts``，不依赖 Ryu；主机接入链路是否带端口号
        不影响图连通性（端口号由 M3 的流表模块使用）。
        """
        cap = config.BW_CAPACITY_MBPS
        if profile is not None:
            cap = config.get_profile(profile)["link_capacity_mbps"]
        graph = cls(capacity_mbps=cap)

        for node in snapshot.get("nodes", ()):
            if node.get("type") == "switch" and node.get("dpid") is not None:
                graph.add_node(int(node["dpid"]))
            elif node.get("id") is not None:
                try:
                    graph.add_node(switch_id(node["id"]))
                except ValueError:
                    pass

        for link in snapshot.get("links", ()):
            if link.get("type") != "switch":
                continue
            u = link.get("src_dpid")
            v = link.get("dst_dpid")
            if u is None:
                u = link.get("src")
            if v is None:
                v = link.get("dst")
            try:
                u, v = switch_id(u), switch_id(v)
            except (TypeError, ValueError):
                continue
            graph.add_link(
                u, v,
                capacity_mbps=link.get("capacity_mbps") or cap,
                weight=link.get("weight") or 1.0,
                kind="switch")

        for host in snapshot.get("hosts", ()):
            name = host.get("name") or host.get("id")
            switch = host.get("switch")
            if not name or switch is None:
                continue
            try:
                sw = switch_id(switch)
            except (TypeError, ValueError):
                continue
            graph.add_link(name, sw,
                           capacity_mbps=cap,
                           weight=1.0,
                           kind="host")
        return graph

    def __len__(self):
        return len(self._adj)

    def __contains__(self, node):
        return normalize_node(node) in self._adj

    def __repr__(self):
        return ("NetworkGraph(nodes=%d, links=%d, version=%d)"
                % (len(self._adj), len(self.edges()), self.version))
