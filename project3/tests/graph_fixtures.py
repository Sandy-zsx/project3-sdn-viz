# -*- coding: utf-8 -*-
"""M2 算法测试用的确定性随机图与暴力参考实现。"""

from __future__ import annotations

import itertools
import math
import random

from ryu_app.graph import NetworkGraph, node_sort_key

HOSTS = ("h1", "h2", "h3", "h4")


def random_connected_graph(seed, n_switches=8, extra_edges=4,
                           weighted=True, n_hosts=4, capacity_mbps=10):
    """随机生成树 + 额外边 + 主机叶子；同一 seed 完全可复现。"""
    rng = random.Random(int(seed))
    graph = NetworkGraph(capacity_mbps=capacity_mbps)
    switches = list(range(1, n_switches + 1))
    for node in switches:
        graph.add_node(node)

    for i in range(1, n_switches):
        parent = rng.randrange(i)
        weight = rng.randint(1, 5) if weighted else 1.0
        graph.add_link(switches[parent], switches[i], weight=weight)

    candidates = [(a, b) for a in switches for b in switches
                  if a < b and not graph.has_link(a, b)]
    rng.shuffle(candidates)
    for a, b in candidates[:max(0, extra_edges)]:
        weight = rng.randint(1, 5) if weighted else 1.0
        graph.add_link(a, b, weight=weight)

    host_switches = rng.sample(switches, min(n_hosts, len(switches)))
    for host, switch in zip(HOSTS, host_switches):
        graph.add_link(host, switch, kind="host", weight=1.0)
    return graph


def path_cost(graph, path):
    total = 0.0
    for u, v in zip(path, path[1:]):
        link = graph.link(u, v)
        if link is None:
            return math.inf
        total += link.weight
    return total


def path_is_valid(testcase, graph, path, src, dst):
    testcase.assertTrue(path, "路径为空")
    testcase.assertEqual(path[0], src)
    testcase.assertEqual(path[-1], dst)
    testcase.assertEqual(len(path), len(set(path)), "路径含环：%r" % (path,))
    for u, v in zip(path, path[1:]):
        testcase.assertIsNotNone(graph.link(u, v), "路径含不存在的边：%r-%r"
                                 % (u, v))


def brute_shortest_cost(graph, src, dst):
    """DFS 枚举全部简单路径；只用于 n<=7 的小图。"""
    best = [math.inf]

    def visit(node, visited, cost):
        if cost >= best[0]:
            return
        if node == dst:
            best[0] = cost
            return
        for nbr in graph.neighbors(node):
            if nbr in visited:
                continue
            link = graph.link(node, nbr)
            visit(nbr, visited | {nbr}, cost + link.weight)

    visit(src, {src}, 0.0)
    return best[0]


def brute_mst_weight(graph, nodes=None):
    """枚举 n-1 条边的最小连通生成树权重；只用于小图。"""
    node_set = set(graph.switch_nodes() if nodes is None
                   else [int(n) for n in nodes])
    if len(node_set) <= 1:
        return 0.0
    edges = [link for link in graph.switch_links()
             if link.a in node_set and link.b in node_set]
    need = len(node_set) - 1
    best = math.inf
    for combo in itertools.combinations(edges, need):
        parent = {node: node for node in node_set}

        def find(node):
            while parent[node] != node:
                parent[node] = parent[parent[node]]
                node = parent[node]
            return node

        ok = True
        total = 0.0
        for link in combo:
            ra, rb = find(link.a), find(link.b)
            if ra == rb:
                ok = False
                break
            parent[rb] = ra
            total += link.weight
        if ok and len({find(n) for n in node_set}) == 1:
            best = min(best, total)
    return best


def independent_bfs_tree_path(adj, src, dst):
    """测试侧的独立 BFS，避免与实现共用同一个函数。"""
    if src not in adj or dst not in adj:
        return None
    prev = {src: None}
    queue = [src]
    while queue:
        node = queue.pop(0)
        for nbr in sorted(adj.get(node, {}), key=node_sort_key):
            if nbr in prev:
                continue
            prev[nbr] = node
            queue.append(nbr)
    if dst not in prev:
        return None
    path = []
    node = dst
    while node is not None:
        path.append(node)
        node = prev[node]
    return list(reversed(path))
