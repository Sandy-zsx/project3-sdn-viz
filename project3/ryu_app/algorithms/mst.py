# -*- coding: utf-8 -*-
"""策略 B：最小生成树（Kruskal + Prim）与树路径（M2-03 ~ M2-05）。

MST 只在**交换机间链路**上计算；主机是叶子，不参与生成树选择，但查找
主机到主机的路径时会把主机接入边临时挂到树上，因此路径仍然完整。

复杂度：

- Kruskal：排序 O(E log E) + 并查集近似 O(E α(V))；
- Prim：二叉堆 O((V+E) log V)；
- 树路径：BFS O(V+E)，单流很小；
- :class:`MSTCache` 在拓扑结构变化（``graph.version`` 改变）时重算，
  端口负载变化不会触发重算。

正确性：Kruskal 按权重升序取不成环边，得到最小生成森林；图连通时边数
V-1。Prim 从最小节点出发，每次取连接已选集合的最小边；两种实现互相
校验。树路径唯一，BFS 在树上找到的即唯一简单路径。
"""

from __future__ import annotations

import heapq
import math
from collections import deque
from dataclasses import dataclass, field

from ryu_app.algorithms.metrics import now_ms
from ryu_app.algorithms.result import PathResult
from ryu_app.graph import normalize_node, node_sort_key


def default_weight(graph, u, v, link):
    return link.weight


@dataclass
class MSTResult(object):
    edges: list = field(default_factory=list)       # [(u, v, weight)]
    total_weight: float = 0.0
    nodes: set = field(default_factory=set)

    @property
    def connected(self):
        return len(self.nodes) <= 1 or len(self.edges) == len(self.nodes) - 1

    def adjacency(self):
        adj = {node: {} for node in self.nodes}
        for u, v, weight in self.edges:
            adj[u][v] = weight
            adj[v][u] = weight
        return adj

    def tree_adjacency(self, graph):
        """MST 边 + 主机接入边；主机接入交换机必须在树里。"""
        adj = self.adjacency()
        for link in graph.host_links():
            a, b = link.a, link.b
            if isinstance(a, int):
                switch, host = a, b
            elif isinstance(b, int):
                switch, host = b, a
            else:
                continue
            if switch not in adj:
                continue
            adj[switch][host] = link.weight
            adj[host] = {switch: link.weight}
        return adj

    def to_dict(self):
        return {
            "edges": [{"src": u, "dst": v, "weight": w}
                      for u, v, w in self.edges],
            "total_weight": self.total_weight,
            "n_nodes": len(self.nodes),
            "connected": self.connected,
        }


class _UnionFind(object):
    def __init__(self, nodes):
        self.parent = {node: node for node in nodes}
        self.rank = {node: 0 for node in nodes}

    def find(self, node):
        parent = self.parent[node]
        while parent != self.parent[parent]:
            parent = self.parent[parent]
        while node != parent:
            nxt = self.parent[node]
            self.parent[node] = parent
            node = nxt
        return parent

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        if self.rank[ra] < self.rank[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank[ra] == self.rank[rb]:
            self.rank[ra] += 1
        return True


def _candidate_edges(graph, nodes, weight_fn):
    node_set = set(nodes)
    result = []
    for link in graph.switch_links():
        if link.a not in node_set or link.b not in node_set:
            continue
        try:
            weight = float(weight_fn(graph, link.a, link.b, link))
        except (TypeError, ValueError, ZeroDivisionError):
            continue
        if not math.isfinite(weight):
            continue
        a, b = sorted((link.a, link.b), key=node_sort_key)
        result.append((weight, a, b))
    return result


def kruskal(graph, nodes=None, weight_fn=None):
    """Kruskal MST；``nodes`` 默认是全部交换机节点。"""
    weight_fn = weight_fn or default_weight
    node_set = set(graph.switch_nodes() if nodes is None else
                   [normalize_node(n) for n in nodes])
    sorted_edges = sorted(
        _candidate_edges(graph, node_set, weight_fn),
        key=lambda item: (item[0], node_sort_key(item[1]),
                          node_sort_key(item[2])))
    uf = _UnionFind(node_set)
    chosen = []
    total = 0.0
    for weight, u, v in sorted_edges:
        if uf.union(u, v):
            chosen.append((u, v, weight))
            total += weight
            if len(chosen) == max(0, len(node_set) - 1):
                break
    return MSTResult(edges=chosen, total_weight=total, nodes=node_set)


def prim(graph, nodes=None, weight_fn=None, root=None):
    """Prim MST；根默认取排序键最小的交换机，结果与 Kruskal 权重相同。"""
    weight_fn = weight_fn or default_weight
    node_set = set(graph.switch_nodes() if nodes is None else
                   [normalize_node(n) for n in nodes])
    if not node_set:
        return MSTResult(nodes=node_set)

    start = normalize_node(root) if root is not None else min(
        node_set, key=node_sort_key)
    if start not in node_set:
        raise ValueError("Prim 根节点 %r 不在节点集合内" % (root,))

    visited = {start}
    heap = []
    chosen = []
    total = 0.0

    def push_from(node):
        for nbr in graph.neighbors(node):
            if nbr not in node_set or nbr in visited:
                continue
            link = graph.link(node, nbr)
            if link.kind != "switch":
                continue
            try:
                weight = float(weight_fn(graph, node, nbr, link))
            except (TypeError, ValueError, ZeroDivisionError):
                continue
            if not math.isfinite(weight):
                continue
            heapq.heappush(heap, (weight, node_sort_key(node),
                                  node_sort_key(nbr), node, nbr))

    push_from(start)
    while heap and len(visited) < len(node_set):
        weight, _, _, u, v = heapq.heappop(heap)
        if v in visited:
            continue
        visited.add(v)
        a, b = sorted((u, v), key=node_sort_key)
        chosen.append((a, b, weight))
        total += weight
        push_from(v)

    return MSTResult(edges=chosen, total_weight=total, nodes=node_set)


def path_in_adjacency(adj, src, dst):
    """在无向树上 BFS 唯一路径；不可达返回 None。"""
    src, dst = normalize_node(src), normalize_node(dst)
    if src not in adj or dst not in adj:
        return None
    if src == dst:
        return [src]
    prev = {src: None}
    queue = deque([src])
    while queue:
        u = queue.popleft()
        for v in sorted(adj.get(u, {}), key=node_sort_key):
            if v in prev:
                continue
            prev[v] = u
            if v == dst:
                queue.clear()
                break
            queue.append(v)
    if dst not in prev:
        return None
    path = []
    node = dst
    while node is not None:
        path.append(node)
        node = prev[node]
    path.reverse()
    return path


def mst_route(graph, src, dst, weight_fn=None):
    """一次性计算 MST 并查树路径（不缓存；Ryu 内请用 MSTCache）。"""
    src, dst = normalize_node(src), normalize_node(dst)
    started = now_ms()
    mst = kruskal(graph, weight_fn=weight_fn)
    adj = mst.tree_adjacency(graph)
    path = path_in_adjacency(adj, src, dst)
    elapsed = now_ms() - started
    if path is None:
        return PathResult(strategy="mst", src=src, dst=dst,
                          compute_ms=elapsed, reason="no_path")
    cost = 0.0
    for u, v in zip(path, path[1:]):
        cost += adj[u][v]
    return PathResult(strategy="mst", src=src, dst=dst, path=path,
                      cost=cost, compute_ms=elapsed)


class MSTCache(object):
    """拓扑结构不变时复用 MST；拓扑变化自动重算。"""

    def __init__(self, graph, weight_fn=None):
        self.graph = graph
        self.weight_fn = weight_fn or default_weight
        self._mst = None
        self._adj = None
        self._version = None
        self.recompute_count = 0

    def invalidate(self):
        self._mst = None
        self._adj = None
        self._version = None

    def get(self):
        if self._mst is None or self._version != self.graph.version:
            self._mst = kruskal(self.graph, weight_fn=self.weight_fn)
            self._adj = self._mst.tree_adjacency(self.graph)
            self._version = self.graph.version
            self.recompute_count += 1
        return self._mst

    def path(self, src, dst):
        self.get()
        return path_in_adjacency(self._adj, src, dst)

    def route(self, src, dst):
        src, dst = normalize_node(src), normalize_node(dst)
        started = now_ms()
        path = self.path(src, dst)
        elapsed = now_ms() - started
        if path is None:
            return PathResult(strategy="mst", src=src, dst=dst,
                              compute_ms=elapsed, reason="no_path")
        cost = 0.0
        for u, v in zip(path, path[1:]):
            cost += self._adj[u][v]
        return PathResult(strategy="mst", src=src, dst=dst, path=path,
                          cost=cost, compute_ms=elapsed)
