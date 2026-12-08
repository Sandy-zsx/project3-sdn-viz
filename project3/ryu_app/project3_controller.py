#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Project 3 Ryu 控制器：拓扑发现 + 路由服务 + 流表（M1 ~ M3）。

来源
----
由 Project 2 的 ``ryu_app/topo_discovery.py`` 复制后裁剪：

保留
    LLDP 拓扑事件增量发现、``_recompute()``、``_prune_bogus_hosts()``、
    ``_topo_ready()`` / ``_flood_safe()`` 安全闸、沿 BFS 生成树的 PacketOut
    泛洪（不使用 ``OFPP_FLOOD``）、快照与 REST 骨架。

删除
    P2 的 DFS 最长简单路径、精确搜索上限，以及“任务 3”的路径业务接口。
    路径计算与流表下发改由 M2/M3 的新模块实现。

本文件负责把拓扑可靠地发现并暴露出来，M2 的 ``RouteService`` 负责 A/B/C
策略，M3 的 ``FlowManager`` 负责数据流与默认目的流的下发/删除；端口统计在
M5 的 ``stats.py`` 实现。

REST（默认 8080）
-----------------
    GET    /api/health            控制器/拓扑/引擎/策略状态
    GET    /api/topology          统一模型：nodes / links / hosts / mst_edges / meta
    GET    /topology              P2 兼容快照：switches / links / hosts /
                                  spanning_tree / summary
    GET    /api/algo/status       当前策略、活跃流、算法耗时
    POST   /api/algo/switch       切换默认策略（只影响新流）
    POST   /api/route             计算路径 + 下发数据流 + 预留带宽
    DELETE /api/route/{flow_id}   按精确 cookie 删流 + 释放预留
    POST   /api/traffic/start     代理流量引擎：启动泊松到达
    POST   /api/traffic/stop      代理流量引擎：停止并清理
    GET    /api/traffic/status    代理流量引擎：运行状态
    GET    /api/metrics/current   当前 max/avg 利用率与活跃流
    GET    /api/metrics/history   每 2s 一个历史点（?limit=N）
    GET    /api/experiments/scenarios       前端场景回放列表
    GET    /api/experiments/scenarios/<id>  场景逐链路采样

启动::

    /opt/ryu-venv/bin/ryu-manager --observe-links \\
        ryu.app.ofctl_rest ryu_app/project3_controller.py
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter

from eventlet import tpool

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config  # noqa: E402  (必须在 sys.path 调整之后)

from ryu.app.wsgi import ControllerBase, Response, WSGIApplication, route  # noqa: E402
from ryu.base import app_manager  # noqa: E402
from ryu.controller import ofp_event  # noqa: E402
from ryu.controller.handler import (CONFIG_DISPATCHER, MAIN_DISPATCHER,  # noqa: E402
                                    set_ev_cls)
from ryu.lib import hub  # noqa: E402
from ryu.lib.packet import ether_types, ethernet, packet  # noqa: E402
from ryu.ofproto import ofproto_v1_3  # noqa: E402
from ryu.topology import event as topo_event  # noqa: E402

# 只 import、不调用：ryu/topology/api.py 末尾的 require_app 会加载
# ryu.topology.switches，并注册 --observe-links 开关。
#
# **不要**在事件处理器里调用 get_all_switch / get_all_link / get_all_host：
# 那是阻塞式进程内 RPC，会和 switches 应用互相等死。拓扑状态全部由事件增量维护。
import ryu.topology.api  # noqa: E402,F401

from ryu_app.algorithms.metrics import StrategyMetrics  # noqa: E402
from ryu_app.flow_manager import (FlowError, FlowManager,  # noqa: E402
                                  data_cookie)
from ryu_app.graph import NetworkGraph, normalize_node  # noqa: E402
from ryu_app.route_service import (RouteError, RouteService,  # noqa: E402
                                   format_route_log, validate_strategy)
from ryu_app.stats import PortStatsCollector  # noqa: E402

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------
SCENARIO_DIR = os.path.join(config.RESULTS_DIR, "scenarios")
SCENARIO_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")

SETTLE_DELAY = 3.0             # 拓扑事件静默多久后认为稳定
TABLE_MISS_PRIORITY = 0        # table-miss 必须最低
TABLE_MISS_COOKIE = 0          # 绝不与数据流 cookie 混淆
BROADCAST_MAC = "ff:ff:ff:ff:ff:ff"

ROWS, COLS = config.GRID_ROWS, config.GRID_COLS
N_SWITCHES = config.SWITCH_COUNT
EXPECTED_SWITCHES = set(range(1, N_SWITCHES + 1))


def _sw_id(row, col):
    """行优先编号：``(row, col) -> dpid``。"""
    return row * COLS + col + 1


def _expected_links():
    """基准拓扑的 24 条交换机间链路（无序对）。"""
    pairs = set()
    for r in range(ROWS):
        for c in range(COLS - 1):
            pairs.add(frozenset((_sw_id(r, c), _sw_id(r, c + 1))))
    for r in range(ROWS - 1):
        for c in range(COLS):
            pairs.add(frozenset((_sw_id(r, c), _sw_id(r + 1, c))))
    return pairs


EXPECTED_LINKS = _expected_links()

HOST_NAME_TO_MAC = {name: mac for name, (_ip, mac) in config.HOST_ADDR.items()}
MAC_TO_HOST_NAME = {mac: name for name, mac in HOST_NAME_TO_MAC.items()}
EXPECTED_HOSTS = {
    HOST_NAME_TO_MAC[name]: _sw_id(row, col)
    for name, (row, col) in config.HOST_POS.items()
}

# flow_id 同时用于 REST 路径和日志；限制字符集，避免把奇怪字符串写进 URL
# 或 cookie 关联表。真正的 cookie 由控制器分配的 16 位 seq 决定。
FLOW_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


def host_ip_cidr(name):
    """主机 ``h1`` -> ``10.0.0.1/24``；未知主机返回 ``None``。"""
    entry = config.HOST_ADDR.get(name)
    return entry[0] if entry else None


def port_name(port):
    """Ryu 4.x 的 ``Port.name`` 是 bytes，JSON 序列化前统一转 str。"""
    name = getattr(port, "name", "")
    if isinstance(name, bytes):
        return name.decode("utf-8", "replace")
    return name


def bfs_spanning_tree(graph, root):
    """以 root 为根做 BFS，返回 ``(tree_edges, visited)``。"""
    edges = set()
    visited = {root}
    queue = [root]
    while queue:
        node = queue.pop(0)
        for nbr in sorted(graph.get(node, ())):
            if nbr in visited:
                continue
            visited.add(nbr)
            edges.add(frozenset((node, nbr)))
            queue.append(nbr)
    return edges, visited


# --------------------------------------------------------------------------
# Ryu 应用
# --------------------------------------------------------------------------
class Project3Controller(app_manager.RyuApp):
    """Project 3 拓扑发现 + 安全泛洪 + REST 骨架。"""

    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]
    _CONTEXTS = {"wsgi": WSGIApplication}

    def __init__(self, *args, **kwargs):
        super(Project3Controller, self).__init__(*args, **kwargs)
        self._init_state()

        wsgi = kwargs["wsgi"]
        wsgi.register(Project3RestController, {"p3_app": self})

        self.logger.info(
            "Project3Controller 已启动；等待 Mininet 接入并完成 LLDP 发现后"
            "打印拓扑摘要。REST: :%d", config.API_PORT)
        # 异步端口统计：只用 hub 协程发请求/收回复，不调用阻塞 RPC。
        self._stats_hub = hub.spawn(self._stats_loop)

    def _init_state(self):
        """初始化全部内存状态；单测可绕过 RyuApp 直接调用本方法。"""
        # --- 数据平面句柄 ---
        self.datapaths = {}          # dpid -> datapath

        # --- 拓扑原始状态：全部由事件增量维护，不查 RPC ---
        self.all_ports = {}          # dpid -> {所有非保留端口号}
        self.link_dir = {}           # (a,b) -> (port_a, name_a, port_b, name_b)
        self.hosts = {}              # mac -> (dpid, port_no)，来自 EventHostAdd
        self.host_loc = {}           # mac -> (dpid, port_no)，packet-in 学习

        # --- 拓扑派生状态：由 _recompute() 从上面三项纯内存算出 ---
        self.graph = {}              # dpid -> {邻居 dpid}
        self.link_port = {}          # (dpid, 邻居dpid) -> 本端端口号
        self.sw_ports = {}           # dpid -> {承载交换机间链路的端口号}
        self.link_pairs = set()      # {frozenset((a, b))} 去重后的物理链路
        self.half_links = set()      # 只发现单向、暂不算数的链路
        self.link_raw = []           # 便于人眼核对的明细
        self.switch_ids = []

        # --- 生成树（仅用于无环泛洪） ---
        self.tree_edges = set()
        self.tree_ports = {}         # dpid -> {生成树端口号}
        self.tree_root = None
        self.tree_covered = set()

        # --- 策略 / 图 / 流（M2/M3） ---
        self.strategy = config.DEFAULT_STRATEGY
        self.active_flows = {}       # flow_id -> 流信息（含 cookie/path/ports）
        self._flow_seq = 0
        self._udp_port_cursor = config.IPERF_UDP_PORT_MIN - 1
        self.net_graph = None        # NetworkGraph，拓扑变化时重建
        self.route_service = None    # M2 的统一路由入口
        self.metrics = StrategyMetrics()
        self.flow_manager = FlowManager(logger=self.logger)
        self.stats = PortStatsCollector(logger=self.logger)
        self._stats_hub = None
        self._topo_signature = None
        self.default_flows_installed = 0

        # --- 去抖与诊断 ---
        self._gen = 0
        self._topo_settled = False
        self._gated = 0              # 因拓扑未就绪被拦下的泛洪次数
        self._last_link_count = -1
        self._pruned_hosts = 0
        self._odd_ethertypes = {}

    # ---------------------------------------------------------- 交换机接入
    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_features_handler(self, ev):
        datapath = ev.msg.datapath
        self.datapaths[datapath.id] = datapath
        self.logger.info("交换机接入：dpid=%s", datapath.id)

        ofproto = datapath.ofproto
        parser = datapath.ofproto_parser
        match = parser.OFPMatch()
        actions = [parser.OFPActionOutput(
            ofproto.OFPP_CONTROLLER, ofproto.OFPCML_NO_BUFFER)]
        self._add_flow_raw(
            datapath, match, actions, priority=TABLE_MISS_PRIORITY,
            cookie=TABLE_MISS_COOKIE)

    def _add_flow_raw(self, datapath, match, actions, priority, cookie=0,
                      idle_timeout=0, hard_timeout=0):
        ofproto = datapath.ofproto
        parser = datapath.ofproto_parser
        inst = [parser.OFPInstructionActions(
            ofproto.OFPIT_APPLY_ACTIONS, actions)]
        mod = parser.OFPFlowMod(
            datapath=datapath, cookie=cookie, priority=priority,
            idle_timeout=idle_timeout, hard_timeout=hard_timeout,
            match=match, instructions=inst)
        datapath.send_msg(mod)

    # ---------------------------------------------------------- 拓扑事件
    @set_ev_cls(topo_event.EventSwitchEnter)
    def switch_enter_handler(self, ev):
        sw = ev.switch
        self.datapaths.setdefault(sw.dp.id, sw.dp)
        ports = self.all_ports.setdefault(sw.dp.id, set())
        for port in sw.ports:
            if not port.is_reserved():
                ports.add(port.port_no)
        self._on_topology_change("SwitchEnter")

    @set_ev_cls(topo_event.EventSwitchLeave)
    def switch_leave_handler(self, ev):
        dpid = ev.switch.dp.id
        self.all_ports.pop(dpid, None)
        self.datapaths.pop(dpid, None)
        for key in [k for k in self.link_dir if dpid in k]:
            del self.link_dir[key]
        self._on_topology_change("SwitchLeave")

    @set_ev_cls(topo_event.EventPortAdd)
    def port_add_handler(self, ev):
        port = ev.port
        if not port.is_reserved():
            self.all_ports.setdefault(port.dpid, set()).add(port.port_no)
        self._on_topology_change("PortAdd")

    @set_ev_cls(topo_event.EventPortDelete)
    def port_delete_handler(self, ev):
        port = ev.port
        self.all_ports.get(port.dpid, set()).discard(port.port_no)
        for key in [k for k in self.link_dir
                    if k[0] == port.dpid and self.link_dir[k][0] == port.port_no]:
            del self.link_dir[key]
        self._on_topology_change("PortDelete")

    @set_ev_cls(topo_event.EventLinkAdd)
    def link_add_handler(self, ev):
        link = ev.link
        self.link_dir[(link.src.dpid, link.dst.dpid)] = (
            link.src.port_no, port_name(link.src),
            link.dst.port_no, port_name(link.dst))
        self._on_topology_change("LinkAdd")

    @set_ev_cls(topo_event.EventLinkDelete)
    def link_delete_handler(self, ev):
        link = ev.link
        self.link_dir.pop((link.src.dpid, link.dst.dpid), None)
        self._on_topology_change("LinkDelete")

    @set_ev_cls(topo_event.EventHostAdd)
    def host_add_handler(self, ev):
        host = ev.host
        loc = (host.port.dpid, host.port.port_no)
        self.hosts[host.mac] = loc
        self.host_loc[host.mac] = loc
        self.logger.info("发现主机：mac=%s ip=%s 挂在 dpid=%s 端口 %s",
                         host.mac, host.ipv4, host.port.dpid,
                         host.port.port_no)
        # 主机也是图节点；通用拓扑下首次发现时补建图。不要在这里删数据流：
        # 主机发现通常发生在 pingall 阶段，此时还没有业务流。
        # 但要重新等待静默，否则 /api/health 会在默认目的流安装前就报 ready。
        self._topo_settled = False
        self._topo_signature = self._topology_signature()
        name = MAC_TO_HOST_NAME.get(host.mac)
        if (name and self.net_graph is not None
                and not self.net_graph.has_node(name)):
            self._rebuild_graph(preserve_loads=True)
        self._schedule_report()

    def _on_topology_change(self, reason):
        """任何拓扑变化：立刻重建图与生成树，并延后打印稳定摘要。

        只有结构（交换机/交换机链路/端口/主机位置）真的变化时，才删除
        已装的数据流并重建 ``NetworkGraph``。普通的重复事件不再误删流；
        默认目的流由 :meth:`_refresh_default_flows` 单独替换，只碰
        default cookie。
        """
        self._topo_settled = False
        self._recompute()
        signature = self._topology_signature()
        structural = (self._topo_signature is None
                      or signature != self._topo_signature)
        self._topo_signature = signature

        prev_tree = self.tree_edges
        self._build_spanning_tree()
        if self.tree_edges != prev_tree:
            self.logger.info("生成树已重算：根 s%s，%d 条边，阻塞端口 %d 个",
                             self.tree_root, len(self.tree_edges),
                             sum(len(self.sw_ports.get(d, set())
                                     - self.tree_ports.get(d, set()))
                                 for d in self.switch_ids))
        if structural:
            self._invalidate_installed_flows()
            self._clear_active_flows()
            # 旧流已删，旧图上的 reserved 不能带进新图，否则会永久虚占带宽。
            self._rebuild_graph(preserve_loads=False)

        if len(self.link_pairs) != self._last_link_count:
            self._last_link_count = len(self.link_pairs)
            self.logger.info(
                "拓扑进度：交换机 %d，链路 %d，半条链路 %d，"
                "树覆盖 %d/%d，泛洪就绪 %s",
                len(self.all_ports), len(self.link_pairs),
                len(self.half_links), len(self.tree_covered), len(self.graph),
                "是" if (self.switch_ids and
                         self._flood_safe(self.switch_ids[0])) else "否")
        self.logger.debug("拓扑变化(%s)：交换机 %d 台，链路 %d 条",
                          reason, len(self.switch_ids), len(self.link_pairs))
        self._schedule_report()

    def _recompute(self):
        """从本地状态重算派生拓扑；纯内存计算，不做任何 RPC。"""
        directed = self.link_dir
        all_ports = self.all_ports

        half = set(frozenset((a, b)) for (a, b) in directed
                   if (b, a) not in directed)

        graph = {dpid: set() for dpid in all_ports}
        link_port = {}
        sw_ports = {}
        pairs = set()
        raw = []
        for (a, b), (port_a, name_a, port_b, name_b) in directed.items():
            if (b, a) not in directed:
                continue
            if a not in all_ports or b not in all_ports:
                continue
            pair = frozenset((a, b))
            if pair in pairs:
                continue
            pairs.add(pair)
            graph[a].add(b)
            graph[b].add(a)
            link_port[(a, b)] = port_a
            link_port[(b, a)] = port_b
            sw_ports.setdefault(a, set()).add(port_a)
            sw_ports.setdefault(b, set()).add(port_b)
            raw.append((a, port_a, name_a, b, port_b, name_b))

        self.graph = graph
        self.link_port = link_port
        self.sw_ports = sw_ports
        self.link_pairs = pairs
        self.half_links = half
        self.link_raw = sorted(raw)
        self.switch_ids = sorted(graph)
        self._prune_bogus_hosts()

    def _topology_signature(self):
        """结构指纹：用于区分“真的变了”和 LLDP 的重复事件。"""
        ports = tuple(
            (dpid, tuple(sorted(self.all_ports.get(dpid, ()))))
            for dpid in sorted(self.all_ports))
        hosts = tuple(sorted(
            (mac, dpid, port)
            for mac, (dpid, port) in self.host_loc.items()))
        links = tuple(sorted(tuple(sorted(pair)) for pair in self.link_pairs))
        return (tuple(sorted(self.graph)), links, ports, hosts)

    def _clear_active_flows(self):
        """拓扑结构变化后旧流已失效；清空记录并由新图重新累计预留。"""
        if self.active_flows:
            self.logger.info("拓扑结构变化：清空 %d 条已建流记录",
                             len(self.active_flows))
        self.active_flows.clear()

    def _rebuild_graph(self, preserve_loads=True):
        """从当前快照重建 ``NetworkGraph``；可选保留仍存在链路的负载。"""
        snapshot = self.snapshot_api()
        new_graph = NetworkGraph.from_topology(snapshot)
        old_graph = self.net_graph if preserve_loads else None
        if old_graph is not None:
            for u, v, old_link in old_graph.directed_edges():
                new_link = new_graph.link(u, v)
                if new_link is None:
                    continue
                new_link.set_measured(u, v, old_link.measured_mbps(u, v))
                new_link.set_reserved(u, v, old_link.reserved_mbps(u, v))
        self.net_graph = new_graph
        self.route_service = RouteService(
            new_graph, strategy=self.strategy, metrics=self.metrics)
        # 拓扑重建后立即把已知端口速率写回新图，避免快照短暂显示 0。
        try:
            self.stats.apply_graph(new_graph, self._stats_port)
        except Exception:                                    # noqa: BLE001
            self.logger.exception("重建图后写回利用率失败")

    def _port_for(self, dpid, neighbor):
        """交换机 ``dpid`` 通往 neighbor（交换机或主机）的端口号。"""
        if isinstance(neighbor, int):
            return self.link_port.get((dpid, neighbor))
        mac = HOST_NAME_TO_MAC.get(str(neighbor))
        if mac is None:
            return None
        loc = self.host_loc.get(mac) or self.hosts.get(mac)
        if loc is None or loc[0] != dpid:
            return None
        return loc[1]

    # ---------------------------------------------------------- 端口统计
    def _stats_port(self, u, v):
        """给 ``PortStatsCollector`` 的端口解析器：本端节点 u 的端口号。"""
        if isinstance(u, int):
            return self._port_for(u, v)
        if isinstance(v, int):
            return self._port_for(v, u)
        return None

    @set_ev_cls(ofp_event.EventOFPPortStatsReply, MAIN_DISPATCHER)
    def port_stats_reply_handler(self, ev):
        """异步处理端口统计；绝不调用 get_all_* / ofctl_rest。"""
        try:
            self.stats.handle_reply(ev.msg)
            if self.net_graph is not None:
                self.stats.apply_graph(self.net_graph, self._stats_port)
        except Exception:                                    # noqa: BLE001
            self.logger.exception("处理端口统计回复失败")

    def _stats_loop(self):
        """每 ``STATS_INTERVAL_S`` 发请求并追加一个历史点。"""
        while True:
            try:
                self.stats.request_stats(self.datapaths)
            except Exception:                                # noqa: BLE001
                self.logger.exception("发送端口统计请求失败")
            try:
                self.stats.record(self.strategy, len(self.active_flows))
            except Exception:                                # noqa: BLE001
                self.logger.exception("记录利用率历史失败")
            hub.sleep(config.STATS_INTERVAL_S)

    def reserved_summary(self):
        """当前图上 reserved 带宽合计（用于 M6-05 “stop 后 reserved=0”）。"""
        if self.net_graph is None:
            return {"reserved_mbps_total": 0.0, "reserved_links": 0}
        total = 0.0
        links = 0
        for link in self.net_graph.edges():
            a, b = link.endpoints()
            forward = link.reserved_mbps(a, b)
            reverse = link.reserved_mbps(b, a)
            if forward or reverse:
                links += 1
                total += forward + reverse
        return {"reserved_mbps_total": round(total, 6),
                "reserved_links": links}

    def _link_stats_fields(self, a, b):
        """返回快照里一条链路（方向 a->b）的利用率与 bps 字段。"""
        a = normalize_node(a)
        b = normalize_node(b)
        state = self.stats.link_state.get(frozenset((a, b)), {})
        return {
            "capacity_mbps": state.get("capacity_mbps",
                                       config.BW_CAPACITY_MBPS),
            "utilization": state.get("utilization", 0.0),
            "tx_bps": self.stats.directed_bps.get((a, b), 0.0),
            "rx_bps": self.stats.directed_bps.get((b, a), 0.0),
        }

    def _refresh_default_flows(self):
        """按当前主机位置重装 priority-100 目的流；数据流不受影响。"""
        if self.net_graph is None:
            return 0
        hosts = []
        for name in sorted(config.HOST_ADDR):
            loc = self.host_loc.get(HOST_NAME_TO_MAC[name])
            if loc is None or loc[1] is None:
                continue
            hosts.append({
                "name": name,
                "ip": host_ip_cidr(name).split("/")[0],
                "dpid": loc[0],
                "port": loc[1],
            })
        if not hosts:
            self.logger.warning("主机位置未知，暂不安装默认目的流")
            return 0
        rules = self.flow_manager.plan_default_rules(
            self.net_graph, hosts, self._port_for)
        if not rules:
            self.logger.warning("默认目的流规划为空，保留旧规则")
            return 0
        installed = self.flow_manager.install_default_rules(
            self.datapaths, rules)
        self.default_flows_installed = installed
        self.logger.info(
            "默认目的流已重装：%d 个目的主机 × %d 台交换机 = %d 条规则"
            "（priority=%d，cookie=0x%08x mask=0x%08x）",
            len(hosts), len(self.switch_ids), installed,
            config.RULE_PRIORITY_DEFAULT, config.COOKIE_DEFAULT_BASE,
            config.COOKIE_MASK)
        return installed

    def _prune_bogus_hosts(self):
        """剔除落在交换机间端口上的“假主机”（IPv6 RS/DAD 竞态）。"""
        bogus = []
        stale = 0
        for table in (self.hosts, self.host_loc):
            for mac, (dpid, port) in list(table.items()):
                if dpid not in self.graph:
                    del table[mac]
                    stale += 1
                    continue
                if port in self.sw_ports.get(dpid, ()):
                    del table[mac]
                    if table is self.hosts:
                        bogus.append(mac)
        if stale:
            self.logger.debug("清理 %d 条所属交换机已离线的旧记录", stale)
        if bogus:
            self._pruned_hosts += len(bogus)
            self.logger.info("剔除 %d 条落在交换机间端口上的主机记录：%s%s",
                             len(bogus), "，".join(sorted(bogus)[:6]),
                             " …" if len(bogus) > 6 else "")

    def _build_spanning_tree(self):
        """以最小 dpid 为根重建 BFS 生成树（只用于泛洪）。"""
        if not self.graph:
            self.tree_edges = set()
            self.tree_ports = {}
            self.tree_root = None
            self.tree_covered = set()
            return
        root = min(self.graph)
        edges, covered = bfs_spanning_tree(self.graph, root)
        self.tree_edges = edges
        self.tree_covered = covered
        self.tree_root = root

        tree_ports = {dpid: set() for dpid in self.graph}
        for edge in edges:
            a, b = tuple(edge)
            tree_ports[a].add(self.link_port[(a, b)])
            tree_ports[b].add(self.link_port[(b, a)])
        self.tree_ports = tree_ports

    def _invalidate_installed_flows(self):
        """拓扑变化时删除本项目装过的流（数据流 + 默认流）。

        只按本项目 cookie 基址 + mask 删除；LLDP（cookie 0、priority 0xFFFF）
        与 table-miss（cookie 0、priority 0）不受影响。
        """
        for dpid, datapath in list(self.datapaths.items()):
            ofproto = datapath.ofproto
            parser = datapath.ofproto_parser
            for base in (config.COOKIE_DATA_BASE, config.COOKIE_DEFAULT_BASE):
                mod = parser.OFPFlowMod(
                    datapath=datapath,
                    command=ofproto.OFPFC_DELETE,
                    out_port=ofproto.OFPP_ANY,
                    out_group=ofproto.OFPG_ANY,
                    cookie=base,
                    cookie_mask=config.COOKIE_MASK,
                    match=parser.OFPMatch())
                datapath.send_msg(mod)

    # ---------------------------------------------------------- 去抖 + 快照
    def _schedule_report(self):
        self._gen += 1
        hub.spawn(self._report_worker, self._gen)

    def _report_worker(self, gen):
        hub.sleep(SETTLE_DELAY)
        if gen != self._gen:
            return
        self._topo_settled = True
        ready = bool(self.switch_ids) and all(
            self._flood_safe(d) for d in self.switch_ids)
        self.logger.info(
            "拓扑已静默 %.1fs：交换机 %d，链路 %d，主机 %d，生成树 %d 条边"
            "（根 s%s），泛洪%s",
            SETTLE_DELAY, len(self.switch_ids), len(self.link_pairs),
            len(self._host_records()), len(self.tree_edges), self.tree_root,
            "开闸" if ready else "仍关闭（拓扑不完整）")

        if self._baseline_graph():
            missing = EXPECTED_LINKS - self.link_pairs
            extra = self.link_pairs - EXPECTED_LINKS
            self.logger.info(
                "基线拓扑核对：交换机 %d/%d，链路 %d/%d，%s",
                len(self.switch_ids), N_SWITCHES, len(self.link_pairs),
                len(EXPECTED_LINKS),
                "与 4×4 基准一致" if not missing and not extra
                else "缺少 %d 条、多出 %d 条" % (len(missing), len(extra)))
        elif self.switch_ids:
            self.logger.info("非基准拓扑：按通用模式运行")

        if not ready:
            self.logger.info("拓扑未处于“已稳定且完整”状态，保留上一次快照")
            return
        try:
            self._refresh_default_flows()
        except FlowError as exc:
            self.logger.warning("默认目的流安装失败：%s", exc.message)
        except Exception:                                   # noqa: BLE001
            self.logger.exception("默认目的流安装异常，保留旧规则")
        try:
            self._write_snapshot()
        except Exception:                                   # noqa: BLE001
            self.logger.exception("写拓扑快照失败，拓扑摘要照常输出")

    def _write_snapshot(self):
        """原子写 ``config.DUMP_PATH``；失败不拖累控制器。"""
        data = self.snapshot_compat()
        data["api_topology"] = self.snapshot_api()
        data["generated_at"] = time.time()
        tmp = config.DUMP_PATH + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, config.DUMP_PATH)
        self.logger.info("拓扑快照已写入 %s", config.DUMP_PATH)

    # ---------------------------------------------------------- 转发（仅泛洪）
    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def packet_in_handler(self, ev):
        """学习源 MAC；广播/未知单播沿生成树泛洪。

        M1 不安装按目的转发的流：M3 会预装按目的 IP 的 priority-100 默认流，
        届时已知单播不再进入 packet-in。这里对所有非 LLDP 包都走安全泛洪，
        保证 ARP / ping 在 M1 阶段即可工作，且绝不会成环。
        """
        msg = ev.msg
        datapath = msg.datapath
        dpid = datapath.id
        in_port = msg.match["in_port"]

        pkt = packet.Packet(msg.data)
        eth = pkt.get_protocol(ethernet.ethernet)
        if eth is None:
            return
        if eth.ethertype == ether_types.ETH_TYPE_LLDP:
            return

        self._note_odd_frame(eth, dpid, in_port)

        if in_port not in self.sw_ports.get(dpid, set()):
            self.host_loc[eth.src] = (dpid, in_port)

        self._flood(msg, in_port)

    def _note_odd_frame(self, eth, dpid, in_port):
        """统计“来路不明的控制帧”，用于诊断 Ryu 主机表脏数据。"""
        if eth.ethertype in (ether_types.ETH_TYPE_ARP, ether_types.ETH_TYPE_IP):
            return
        if eth.src in self.hosts or eth.src in self.host_loc:
            return
        if eth.src in EXPECTED_HOSTS:
            return
        try:
            if not int(eth.src.split(":")[0], 16) & 2:
                return
        except (ValueError, IndexError):
            return
        count = self._odd_ethertypes.get(eth.ethertype, 0) + 1
        self._odd_ethertypes[eth.ethertype] = count
        if count == 1:
            self.logger.info(
                "异常控制帧：ethertype=0x%04x src=%s 进入 dpid=%s 端口 %s"
                "（这类帧会被 ryu 误记成主机）",
                eth.ethertype, eth.src, dpid, in_port)

    @staticmethod
    def _is_multicast(mac):
        try:
            return bool(int(mac.split(":")[0], 16) & 1)
        except (ValueError, IndexError):
            return False

    def _flood_safe(self, dpid):
        """现在泛洪是否绝对安全；任何不确定都返回 False（宁可不发）。"""
        if not self._topo_settled:
            return False
        if self.half_links:
            return False
        if not self.all_ports or set(self.graph) != set(self.all_ports):
            return False
        if self.tree_covered != set(self.graph):
            return False
        if dpid not in self.sw_ports:
            return False
        return True

    def _flood(self, msg, in_port):
        """从当前交换机的非阻塞端口泛洪（沿生成树，绝不用 OFPP_FLOOD）。"""
        datapath = msg.datapath
        dpid = datapath.id
        parser = datapath.ofproto_parser
        ofproto = datapath.ofproto

        if not self._flood_safe(dpid):
            self._gated += 1
            if self._gated in (1, 10, 100) or self._gated % 1000 == 0:
                self.logger.warning(
                    "拓扑尚未发现完整，暂不泛洪（已丢 %d 个包）；"
                    "半条链路 %d，已发现交换机 %d，图 %d 节点，树覆盖 %d",
                    self._gated, len(self.half_links), len(self.all_ports),
                    len(self.graph), len(self.tree_covered))
            return

        blocked = (self.sw_ports.get(dpid, set())
                   - self.tree_ports.get(dpid, set()))
        out_ports = self.all_ports.get(dpid, set()) - blocked - {in_port}
        if not out_ports:
            return

        actions = [parser.OFPActionOutput(p) for p in sorted(out_ports)]
        out = parser.OFPPacketOut(
            datapath=datapath, buffer_id=ofproto.OFP_NO_BUFFER,
            in_port=in_port, actions=actions, data=msg.data)
        datapath.send_msg(out)

    # ---------------------------------------------------------- 主机 / 策略
    def _discovered_hosts(self):
        """合并 ryu EventHostAdd 与 packet-in 学习表：mac -> (dpid, port)。"""
        merged = {}
        for mac, (dpid, port) in self.hosts.items():
            merged[mac] = (dpid, port)
        for mac, (dpid, port) in self.host_loc.items():
            merged.setdefault(mac, (dpid, port))
        return merged

    def _host_records(self):
        """REST 用的主机列表；基准拓扑下把未发现的 h1..h4 也列出。"""
        records = {}
        for mac, (dpid, port) in self._discovered_hosts().items():
            name = MAC_TO_HOST_NAME.get(mac)
            cidr = host_ip_cidr(name) if name else None
            records[mac] = {
                "id": name or mac,
                "name": name,
                "mac": mac,
                "ip": cidr.split("/")[0] if cidr else None,
                "ip_cidr": cidr,
                "dpid": dpid,
                "switch": "s%d" % dpid,
                "port": str(port) if port is not None else None,
                "discovered": True,
            }

        if self._baseline_graph():
            for mac, dpid in EXPECTED_HOSTS.items():
                if mac in records:
                    continue
                free = sorted(self.all_ports.get(dpid, set())
                              - self.sw_ports.get(dpid, set()))
                port = free[0] if free else None
                name = MAC_TO_HOST_NAME.get(mac)
                cidr = host_ip_cidr(name) if name else None
                records[mac] = {
                    "id": name or mac,
                    "name": name,
                    "mac": mac,
                    "ip": cidr.split("/")[0] if cidr else None,
                    "ip_cidr": cidr,
                    "dpid": dpid,
                    "switch": "s%d" % dpid,
                    "port": str(port) if port is not None else None,
                    "discovered": False,
                }

        return sorted(records.values(), key=lambda item: str(item["id"]))

    def _resolve_host(self, token):
        """把 ``h1`` 或 MAC 解析成主机端点；未知返回 None。"""
        token = str(token).strip().lower()
        mac = HOST_NAME_TO_MAC.get(token, token)
        if mac not in MAC_TO_HOST_NAME:
            return None
        loc = self.host_loc.get(mac)
        if loc is not None:
            dpid, port = loc
            discovered = True
        elif self._baseline_graph():
            dpid, port = EXPECTED_HOSTS.get(mac), None
            discovered = False
        else:
            return None
        return {
            "name": MAC_TO_HOST_NAME[mac],
            "mac": mac,
            "dpid": dpid,
            "port": port,
            "discovered": discovered,
        }

    # ---------------------------------------------------------- 安全闸
    def _topo_ready(self):
        """路径计算的前置条件：图必须完整且已静默。返回 ``(ok, reason)``。"""
        if not self._topo_settled:
            return False, ("拓扑尚未静默 %.1fs，请等控制器日志出现"
                           "“拓扑已静默”" % SETTLE_DELAY)
        if not self.graph:
            return False, "尚未发现任何交换机"
        if self.half_links:
            return False, ("存在 %d 条只发现单向的链路，图还不完整"
                           % len(self.half_links))
        if set(self.graph) != set(self.all_ports):
            return False, "还有交换机的端口没有发现完"
        return True, ""

    def _alloc_flow_seq(self):
        """分配未被活跃流占用的 16 位 cookie 序号。"""
        used = {int(record.get("flow_seq", -1))
                for record in self.active_flows.values()}
        for _ in range(0x10000):
            self._flow_seq = (self._flow_seq + 1) & 0xFFFF
            if self._flow_seq not in used:
                return self._flow_seq
        raise FlowError("flow_seq_exhausted",
                        "16 位流序号已耗尽，请先清理旧流", 503)

    def _alloc_udp_port(self):
        """在配置范围内分配未被活跃流使用的唯一 UDP 目的端口。"""
        used = {int(record["udp_dst"])
                for record in self.active_flows.values()
                if record.get("udp_dst") is not None}
        low, high = config.IPERF_UDP_PORT_MIN, config.IPERF_UDP_PORT_MAX
        span = high - low + 1
        for _ in range(span):
            self._udp_port_cursor += 1
            if self._udp_port_cursor > high:
                self._udp_port_cursor = low
            if self._udp_port_cursor not in used:
                return self._udp_port_cursor
        raise FlowError("udp_port_exhausted",
                        "UDP 端口池 %d-%d 已耗尽" % (low, high), 503)

    def set_strategy(self, strategy):
        """切换默认策略；只影响之后的新流，绝不改写已建流。"""
        chosen = validate_strategy(strategy)
        self.strategy = chosen
        if self.route_service is not None:
            self.route_service.set_strategy(chosen)
        self.logger.info("策略已切换为 %s（只影响新流，已建流保持原路径）",
                         chosen.upper())
        return chosen

    def route_request(self, src, dst, flow_id=None, rate_mbps=None,
                      duration_s=None, strategy=None, udp_dst=None):
        """计算路径、下发数据流、预留带宽；返回 REST 可直接用的字典。

        返回 ``(payload, error_code, message, status)``；``status == 200``
        表示已经完成路径计算和流表下发。
        """
        ok, reason = self._topo_ready()
        if not ok:
            return None, "topology_not_ready", reason, 503
        src_host = self._resolve_host(src)
        dst_host = self._resolve_host(dst)
        if src_host is None or dst_host is None:
            unknown = src if src_host is None else dst
            return None, "host_not_found", "未知主机：%s" % unknown, 404
        if (not src_host["discovered"] or src_host["port"] is None
                or not dst_host["discovered"] or dst_host["port"] is None):
            return (None, "host_location_unknown",
                    "主机位置尚未学习到，先 pingall 再发流", 503)

        if flow_id is not None:
            flow_id = str(flow_id).strip()
            if not FLOW_ID_RE.match(flow_id):
                return (None, "invalid_flow_id",
                        "flow_id 只允许 1-64 位字母/数字/._:-", 400)
            if flow_id in self.active_flows:
                return None, "flow_exists", "flow_id 已存在：%s" % flow_id, 409

        try:
            demand = 0.0 if rate_mbps is None else float(rate_mbps)
            duration = (config.MEAN_DURATION_S if duration_s is None
                        else float(duration_s))
        except (TypeError, ValueError):
            return None, "invalid_parameter", "rate/duration 必须是数字", 400
        if not math.isfinite(demand) or demand < 0:
            return None, "invalid_parameter", "rate_mbps 必须 >= 0", 400
        if not math.isfinite(duration) or duration <= 0:
            return None, "invalid_parameter", "duration_s 必须 > 0", 400

        if udp_dst is not None:
            try:
                udp_dst = int(udp_dst)
            except (TypeError, ValueError):
                return None, "invalid_udp_port", "udp_dst 必须是整数", 400
            if not 1 <= udp_dst <= 65535:
                return None, "invalid_udp_port", "udp_dst 必须在 1..65535", 400
            if any(record.get("udp_dst") == udp_dst
                   for record in self.active_flows.values()):
                return (None, "udp_port_in_use",
                        "udp_dst %d 已被活跃流占用" % udp_dst, 409)

        if self.net_graph is None or self.route_service is None:
            return None, "topology_not_ready", "图模型尚未构建", 503
        try:
            result = self.route_service.route(
                src_host["name"], dst_host["name"], demand_mbps=demand,
                strategy=strategy)
        except RouteError as exc:
            return None, exc.code, exc.message, exc.status
        except FlowError as exc:
            return None, exc.code, exc.message, exc.status
        if not result.get("ok"):
            return (None, "no_path",
                    "策略 %s 找不到 %s -> %s 的可行路径"
                    % (result.get("strategy"), src_host["name"],
                       dst_host["name"]), 404)

        path = [normalize_node(node) for node in result["path"]]
        switch_path = [node for node in path if isinstance(node, int)]
        src_ip = host_ip_cidr(src_host["name"]).split("/")[0]
        dst_ip = host_ip_cidr(dst_host["name"]).split("/")[0]
        try:
            flow_seq = self._alloc_flow_seq()
            if flow_id is None:
                for _ in range(0x10000):
                    candidate = "f%05d" % flow_seq
                    if candidate not in self.active_flows:
                        flow_id = candidate
                        break
                    flow_seq = self._alloc_flow_seq()
                if flow_id is None:
                    raise FlowError("flow_id_exhausted",
                                    "无法分配未占用的 flow_id", 503)
            if udp_dst is None:
                udp_dst = self._alloc_udp_port()
            rules = FlowManager.plan_data_rules(
                path, src_ip, dst_ip, udp_dst, flow_seq, duration,
                self._port_for)
            installed = self.flow_manager.install_data_rules(
                self.datapaths, rules)
        except FlowError as exc:
            return None, exc.code, exc.message, exc.status
        except Exception as exc:                            # noqa: BLE001
            self.logger.exception("下发数据流失败")
            return None, "flow_install_failed", str(exc), 500

        reserved_links = []
        try:
            for u, v in zip(path, path[1:]):
                self.net_graph.add_reserved(u, v, demand)
                reserved_links.append((u, v))
        except Exception:                                   # noqa: BLE001
            # 预留失败：撤销刚下发的规则，避免流表与控制器状态不一致。
            self.flow_manager.delete_data_flow(
                self.datapaths, data_cookie(flow_seq),
                [rule.dpid for rule in rules])
            self.logger.exception("预留带宽失败，已回滚流表")
            return None, "reserve_failed", "预留带宽失败，已回滚", 500

        cookie = data_cookie(flow_seq)
        record = {
            "flow_id": flow_id,
            "flow_seq": flow_seq,
            "cookie": cookie,
            "udp_dst": udp_dst,
            "src": src_host["name"],
            "dst": dst_host["name"],
            "src_ip": src_ip,
            "dst_ip": dst_ip,
            "rate_mbps": demand,
            "duration_s": duration,
            "strategy": result["strategy"],
            "path": result["path"],
            "switch_path": result["switch_path"],
            "hops": result["hops"],
            "compute_ms": result["compute_ms"],
            "reserved_links": reserved_links,
            "rules": [rule.to_dict() for rule in rules],
            "created_at": time.time(),
        }
        self.active_flows[flow_id] = record
        self.logger.info(
            "%s flow_id=%s cookie=0x%08x udp_dst=%d switches=%d",
            format_route_log(result, demand), flow_id, cookie, udp_dst,
            installed)

        payload = dict(result)
        payload.update({
            "ok": True,
            "flow_id": flow_id,
            "flow_seq": flow_seq,
            "cookie": "0x%08x" % cookie,
            "udp_dst": udp_dst,
            "rate_mbps": demand,
            "duration_s": duration,
            "flows_installed": installed,
        })
        return payload, None, "", 200

    def delete_flow(self, flow_id):
        """按 cookie 精确删除一条数据流并释放预留；未知流返回 404。"""
        flow_id = str(flow_id)
        record = self.active_flows.get(flow_id)
        if record is None:
            return (None, "flow_not_found",
                    "未知 flow_id：%s" % flow_id, 404)
        dpids = [rule["dpid"] for rule in record.get("rules", [])]
        removed = self.flow_manager.delete_data_flow(
            self.datapaths, record["cookie"], dpids or None)
        if self.net_graph is not None:
            for u, v in record.get("reserved_links", ()):
                link = self.net_graph.link(u, v)
                if link is not None:
                    link.release_reserved(u, v, record["rate_mbps"])
        del self.active_flows[flow_id]
        self.logger.info(
            "[Traffic] Flow %s %s->%s deleted (cookie=0x%08x, "
            "switches=%d, released=%.1fMbps)",
            flow_id, record["src"], record["dst"], record["cookie"],
            removed, record["rate_mbps"])
        return ({
            "ok": True,
            "flow_id": flow_id,
            "removed": removed,
            "released_mbps": record["rate_mbps"],
            "cookie": "0x%08x" % record["cookie"],
            "active_flows": len(self.active_flows),
        }, None, "", 200)

    # ---------------------------------------------------------- 快照 / JSON
    def _collect(self):
        """把发现的拓扑整理成统一结构（报告、快照、REST 共用）。"""
        discovered_links = set(self.link_pairs)
        discovered_hosts = {}
        for mac, (dpid, _port) in self.hosts.items():
            discovered_hosts[mac] = dpid
        for mac, (dpid, _port) in self.host_loc.items():
            discovered_hosts.setdefault(mac, dpid)
        hosts_per_dpid = Counter(discovered_hosts.values())

        degrees = {dpid: len(self.graph.get(dpid, ()))
                   for dpid in self.switch_ids}
        n_links = len(discovered_links)
        n_nodes = len(self.switch_ids)
        cycles = n_links - n_nodes + 1 if n_nodes else 0

        return {
            "switches": self.switch_ids,
            "links": discovered_links,
            "half_links": self.half_links,
            "link_raw": self.link_raw,
            "hosts": discovered_hosts,
            "hosts_per_dpid": hosts_per_dpid,
            "degrees": degrees,
            "n_links": n_links,
            "n_nodes": n_nodes,
            "cycles": cycles,
            "tree_root": self.tree_root,
            "tree_edges": self.tree_edges,
            "tree_covered": self.tree_covered,
        }

    def _baseline_graph(self):
        """当前图是否就是 4×4 基准拓扑（决定静态主机兜底与校验模式）。"""
        if set(self.graph) != EXPECTED_SWITCHES:
            return False
        if self.link_pairs != EXPECTED_LINKS:
            return False
        for table in (self.hosts, self.host_loc):
            for mac, (dpid, _port) in table.items():
                if EXPECTED_HOSTS.get(mac) != dpid:
                    return False
        return True

    def _flood_ready(self):
        return bool(self.switch_ids) and all(
            self._flood_safe(d) for d in self.switch_ids)

    def snapshot_api(self):
        """统一模型：nodes / links / hosts / mst_edges / meta。"""
        c = self._collect()
        host_records = self._host_records()

        nodes = [{
            "id": "s%d" % dpid,
            "name": "s%d" % dpid,
            "type": "switch",
            "dpid": dpid,
            "degree": c["degrees"].get(dpid, 0),
            "ports": [str(p) for p in sorted(self.all_ports.get(dpid, ()))],
        } for dpid in c["switches"]]

        links = []
        for a, pa, na, b, pb, nb in c["link_raw"]:
            links.append({
                "id": "s%d-s%d" % (a, b),
                "type": "switch",
                "src": "s%d" % a,
                "dst": "s%d" % b,
                "src_dpid": a,
                "dst_dpid": b,
                "src_port": str(pa),
                "dst_port": str(pb),
                "src_name": na,
                "dst_name": nb,
                "weight": 1.0,
                "status": "up",
                **self._link_stats_fields(a, b),
            })

        host_links = []
        for host in host_records:
            if host["dpid"] is None or host["port"] is None:
                continue
            host_links.append({
                "id": "%s-s%d" % (host["id"], host["dpid"]),
                "type": "host",
                "src": host["id"],
                "dst": host["switch"],
                "src_dpid": None,
                "dst_dpid": host["dpid"],
                "src_port": host["port"],
                "dst_port": host["port"],
                "host": host["id"],
                "weight": 1.0,
                "status": "up",
                **self._link_stats_fields(host["id"], host["dpid"]),
            })

        summary = self.stats.summary()
        return {
            "ok": True,
            "nodes": nodes,
            "links": links + host_links,
            "hosts": host_records,
            "mst_edges": [],
            "meta": {
                "strategy": self.strategy,
                "available_strategies": list(config.STRATEGIES),
                "active_flows": len(self.active_flows),
                "n_switches": c["n_nodes"],
                "n_switch_links": c["n_links"],
                "n_hosts": len(host_records),
                "n_host_links": len(host_links),
                "n_cycles": c["cycles"],
                "topo_settled": self._topo_settled,
                "flood_ready": self._flood_ready(),
                "baseline_match": self._baseline_graph(),
                "mst_ready": False,
                "max_utilization": summary["max_utilization"],
                "avg_utilization": summary["avg_utilization"],
            },
        }

    def snapshot_compat(self):
        """P2 / sdn-viz 兼容快照：switches / links / hosts / spanning_tree。"""
        c = self._collect()
        host_records = self._host_records()

        return {
            "topo_settled": self._topo_settled,
            "mode": "baseline" if self._baseline_graph() else "generic",
            "baseline_match": self._baseline_graph(),
            "flood_ready": self._flood_ready(),
            "switches": [{
                "dpid": d,
                "degree": c["degrees"].get(d, 0),
                "ports": sorted(self.all_ports.get(d, ())),
            } for d in c["switches"]],
            "links": [{
                "src_dpid": a,
                "src_port": pa,
                "src_name": na,
                "dst_dpid": b,
                "dst_port": pb,
                "dst_name": nb,
                "weight": 1.0,
                **self._link_stats_fields(a, b),
            } for a, pa, na, b, pb, nb in c["link_raw"]],
            "hosts": [{
                "mac": host["mac"],
                "dpid": host["dpid"],
                "port": (None if host["port"] is None
                         else int(host["port"])),
                "name": host["name"],
                "ip": host["ip"],
                "discovered": host["discovered"],
            } for host in host_records],
            "half_links": [sorted(p) for p in sorted(c["half_links"], key=sorted)],
            "graph": {str(d): sorted(self.graph.get(d, ()))
                      for d in c["switches"]},
            "spanning_tree": {
                "root": c["tree_root"],
                "edges": [sorted(e) for e in sorted(c["tree_edges"], key=sorted)],
                "blocked_ports": {
                    str(d): sorted(self.sw_ports.get(d, set())
                                   - self.tree_ports.get(d, set()))
                    for d in c["switches"]},
            },
            "host_links": [{
                "host": host["id"],
                "switch": host["switch"],
                "port": host["port"],
                **self._link_stats_fields(host["id"], host["dpid"]),
            } for host in host_records
                if host["dpid"] is not None and host["port"] is not None],
            "summary": {
                "n_switches": c["n_nodes"],
                "n_switch_links": c["n_links"],
                "n_hosts": len(host_records),
                "n_host_links": sum(
                    1 for host in host_records
                    if host["dpid"] is not None and host["port"] is not None),
                "n_cycles": c["cycles"],
                "n_tree_edges": len(c["tree_edges"]),
            },
        }

    def health_payload(self):
        c = self._collect()
        ok, reason = self._topo_ready()
        return {
            "ok": True,
            "controller": "project3",
            "strategy": self.strategy,
            "available_strategies": list(config.STRATEGIES),
            "topology": {
                "ready": ok,
                "reason": reason,
                "settled": self._topo_settled,
                "flood_ready": self._flood_ready(),
                "switches": c["n_nodes"],
                "switch_links": c["n_links"],
                "hosts": len(self._host_records()),
            },
            "engine": {
                # /api/health 不主动查询引擎（避免把 HTTP 等待带进事件循环）；
                # 实时状态看 /api/traffic/status，离线时该接口返回 503。
                "status": "proxied",
                "url": config.ENGINE_BASE,
                "status_endpoint": "/api/traffic/status",
            },
        }


# --------------------------------------------------------------------------
# REST
# --------------------------------------------------------------------------
class Project3RestController(ControllerBase):
    """Project 3 REST 接口（M1 骨架）。"""

    def __init__(self, req, link, data, **config_kwargs):
        super(Project3RestController, self).__init__(
            req, link, data, **config_kwargs)
        self.p3 = data["p3_app"]

    @staticmethod
    def _json(obj, status=200):
        return Response(content_type="application/json", status=status,
                        body=json.dumps(obj, ensure_ascii=False))

    @staticmethod
    def _error(status, code, message):
        return Project3RestController._json(
            {"ok": False, "error": code, "message": message}, status)

    @staticmethod
    def _body(req):
        """解析 JSON 请求体；失败返回 ``(None, 错误信息)``。"""
        try:
            body = req.json if req.body else {}
        except Exception as exc:                            # noqa: BLE001
            return None, "JSON 解析失败：%s" % exc
        if not isinstance(body, dict):
            return None, "请求体必须是 JSON 对象"
        return body, ""

    @route("p3", "/api/health", methods=["GET"])
    def get_api_health(self, req, **kwargs):
        return self._json(self.p3.health_payload())

    @route("p3", "/api/topology", methods=["GET"])
    def get_api_topology(self, req, **kwargs):
        return self._json(self.p3.snapshot_api())

    @route("p3", "/topology", methods=["GET"])
    def get_topology(self, req, **kwargs):
        return self._json(self.p3.snapshot_compat())

    @route("p3", "/api/algo/status", methods=["GET"])
    def get_algo_status(self, req, **kwargs):
        return self._json({
            "ok": True,
            "strategy": self.p3.strategy,
            "available_strategies": list(config.STRATEGIES),
            "active_flows": len(self.p3.active_flows),
            "default_flows_installed": self.p3.default_flows_installed,
            "metrics": self.p3.metrics.snapshot(),
        })

    @route("p3", "/api/algo/switch", methods=["POST"])
    def post_algo_switch(self, req, **kwargs):
        body, error = self._body(req)
        if body is None:
            return self._error(400, "invalid_json", error)
        strategy = body.get("strategy")
        if not strategy:
            return self._error(400, "missing_field",
                               "缺少 strategy（spf/mst/custom）")
        previous = self.p3.strategy
        try:
            chosen = self.p3.set_strategy(strategy)
        except RouteError as exc:
            return self._error(exc.status, exc.code, exc.message)
        return self._json({
            "ok": True,
            "previous": previous,
            "strategy": chosen,
            "existing_flows_unchanged": True,
            "message": "只影响之后的新流；已建流保持原路径",
            "active_flows": len(self.p3.active_flows),
        })

    @route("p3", "/api/route", methods=["POST"])
    def post_route(self, req, **kwargs):
        body, error = self._body(req)
        if body is None:
            return self._error(400, "invalid_json", error)
        src, dst = body.get("src"), body.get("dst")
        if not src or not dst:
            return self._error(
                400, "missing_field",
                "缺少 src / dst（例如 \"h1\" / \"h4\"）")
        flow_id = body.get("flow_id")
        rate = body.get("rate_mbps", body.get("demand_mbps"))
        result, code, message, status = self.p3.route_request(
            src, dst, flow_id=flow_id, rate_mbps=rate,
            duration_s=body.get("duration_s"),
            strategy=body.get("strategy"),
            udp_dst=body.get("udp_dst"))
        if status != 200:
            return self._error(status, code, message)
        return self._json(result, status=200)

    @route("p3", "/api/route/{flow_id}", methods=["DELETE"])
    def delete_route(self, req, flow_id=None, **kwargs):
        result, code, message, status = self.p3.delete_flow(flow_id)
        if status != 200:
            return self._error(status, code, message)
        return self._json(result, status=200)

    # ---------------------------------------------------------- 流量引擎代理
    @staticmethod
    def _engine_call(method, path, body=None):
        """代理到流量引擎；用 ``tpool`` 把阻塞 HTTP 移出 Ryu 事件循环。

        引擎离线/超时统一返回 503 ``traffic_engine_unavailable``，不抛 500。
        """
        url = config.ENGINE_BASE.rstrip("/") + path
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        def call():
            request = urllib.request.Request(
                url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(
                        request, timeout=config.RYU_PROXY_TIMEOUT_S) as resp:
                    return resp.status, json.loads(
                        resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                raw = exc.read().decode("utf-8", "replace")
                try:
                    payload = json.loads(raw)
                except ValueError:
                    payload = {"ok": False, "error": "engine_error",
                               "message": raw}
                return exc.code, payload

        try:
            return tpool.execute(call)
        except Exception as exc:                             # noqa: BLE001
            return 503, {
                "ok": False,
                "error": "traffic_engine_unavailable",
                "message": "流量引擎离线或超时：%s" % exc,
                "engine": config.ENGINE_BASE,
            }

    @route("p3", "/api/traffic/start", methods=["POST"])
    def post_traffic_start(self, req, **kwargs):
        body, error = self._body(req)
        if body is None:
            return self._error(400, "invalid_json", error)
        status, payload = self._engine_call("POST", "/start", body)
        return self._json(payload, status)

    @route("p3", "/api/traffic/stop", methods=["POST"])
    def post_traffic_stop(self, req, **kwargs):
        status, payload = self._engine_call("POST", "/stop", {})
        return self._json(payload, status)

    @route("p3", "/api/traffic/status", methods=["GET"])
    def get_traffic_status(self, req, **kwargs):
        status, payload = self._engine_call("GET", "/status")
        return self._json(payload, status)

    # ---------------------------------------------------------- 指标
    @staticmethod
    def _parse_limit(req, default=60):
        query = getattr(req, "query_string", "") or ""
        if isinstance(query, bytes):
            query = query.decode("utf-8", "replace")
        params = urllib.parse.parse_qs(query)
        raw = params.get("limit", [str(default)])[0]
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return None, "limit 必须是整数"
        return max(0, min(value, config.HISTORY_MAXLEN)), ""

    @route("p3", "/api/metrics/history", methods=["GET"])
    def get_metrics_history(self, req, **kwargs):
        limit, error = self._parse_limit(req, default=60)
        if limit is None:
            return self._error(400, "invalid_parameter", error)
        return self._json(self.p3.stats.history_payload(limit))

    @route("p3", "/api/metrics/current", methods=["GET"])
    def get_metrics_current(self, req, **kwargs):
        payload = self.p3.stats.current_payload(
            strategy=self.p3.strategy,
            active_flows=len(self.p3.active_flows))
        payload.update(self.p3.reserved_summary())
        return self._json(payload)

    # ---------------------------------------------------------- 场景回放
    @route("p3", "/api/experiments/scenarios", methods=["GET"])
    def get_experiment_scenarios(self, req, **kwargs):
        path = os.path.join(SCENARIO_DIR, "index.json")
        try:
            with open(path, "r", encoding="utf-8") as handle:
                return self._json(json.load(handle))
        except FileNotFoundError:
            return self._error(
                503, "scenario_data_unavailable",
                "还没有场景数据；先运行 experiment_compare.py --capture-links")
        except (OSError, ValueError) as exc:
            return self._error(500, "scenario_data_invalid", str(exc))

    @route("p3", "/api/experiments/scenarios/{scenario_id}", methods=["GET"])
    def get_experiment_scenario(self, req, scenario_id=None, **kwargs):
        path = os.path.join(SCENARIO_DIR, "index.json")
        try:
            with open(path, "r", encoding="utf-8") as handle:
                index = json.load(handle)
        except (OSError, ValueError):
            return self._error(
                503, "scenario_data_unavailable",
                "还没有场景数据；先运行 experiment_compare.py --capture-links")
        known = {entry.get("id") for entry in index.get("scenarios", [])}
        if scenario_id not in known or not SCENARIO_ID_RE.match(
                str(scenario_id or "")):
            return self._error(404, "scenario_not_found",
                               "未知场景：%s" % scenario_id)
        path = os.path.join(SCENARIO_DIR, scenario_id + ".json")
        try:
            with open(path, "r", encoding="utf-8") as handle:
                return self._json(json.load(handle))
        except FileNotFoundError:
            return self._error(404, "scenario_not_found",
                               "场景文件不存在：%s" % scenario_id)
        except (OSError, ValueError) as exc:
            return self._error(500, "scenario_data_invalid", str(exc))
