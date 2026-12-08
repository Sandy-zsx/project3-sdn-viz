# -*- coding: utf-8 -*-
"""M1 单测用的假数据平面 / 假事件 / 假 HTTP 请求。

这些 fake 只模拟控制器用到的字段，不依赖 root、Mininet、Ryu 事件循环。
"""

from __future__ import annotations

import json
import logging
import os
import sys
from types import SimpleNamespace

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config  # noqa: E402
from ryu_app.project3_controller import (  # noqa: E402
    Project3Controller, Project3RestController, _sw_id)


# --------------------------------------------------------------------------
# 假 OpenFlow 对象
# --------------------------------------------------------------------------
class FakeOfproto(object):
    OFPP_ANY = 0xffffffff
    OFPG_ANY = 0xffffffff
    OFPFC_ADD = 0
    OFPFC_DELETE = 3
    OFPIT_APPLY_ACTIONS = 4
    OFPP_CONTROLLER = 0xfffffffd
    OFPCML_NO_BUFFER = 0xffff
    OFP_NO_BUFFER = 0xffffffff
    OFPMP_PORT_STATS = 4


class FakeParser(object):
    @staticmethod
    def OFPMatch(**kwargs):
        return SimpleNamespace(kind="match", **kwargs)

    @staticmethod
    def OFPActionOutput(port, *args):
        return SimpleNamespace(kind="action_output", port=port)

    @staticmethod
    def OFPInstructionActions(kind, actions):
        return SimpleNamespace(kind="instruction_actions",
                               inst_kind=kind, actions=actions)

    @staticmethod
    def OFPFlowMod(**kwargs):
        return SimpleNamespace(kind="flow_mod", **kwargs)

    @staticmethod
    def OFPPacketOut(**kwargs):
        return SimpleNamespace(kind="packet_out", **kwargs)

    @staticmethod
    def OFPPortStatsRequest(datapath, flags=0, port_no=0xffffffff):
        return SimpleNamespace(kind="port_stats_request",
                               datapath=datapath, flags=flags,
                               port_no=port_no)


class FakeDatapath(object):
    def __init__(self, dpid):
        self.id = dpid
        self.ofproto = FakeOfproto()
        self.ofproto_parser = FakeParser()
        self.msgs = []

    def send_msg(self, msg):
        self.msgs.append(msg)


class FakePort(object):
    def __init__(self, port_no, name="", reserved=False):
        self.port_no = port_no
        self.name = name.encode("utf-8") if isinstance(name, str) else name
        self._reserved = reserved

    def is_reserved(self):
        return self._reserved


class FakeSwitch(object):
    def __init__(self, dpid, port_nos):
        self.dp = FakeDatapath(dpid)
        self.ports = [FakePort(p) for p in port_nos]


class FakeLinkEnd(object):
    def __init__(self, dpid, port_no, name=""):
        self.dpid = dpid
        self.port_no = port_no
        self.name = name.encode("utf-8") if isinstance(name, str) else name


class FakeLink(object):
    def __init__(self, a, pa, b, pb):
        self.src = FakeLinkEnd(a, pa, "s%d-eth%d" % (a, pa))
        self.dst = FakeLinkEnd(b, pb, "s%d-eth%d" % (b, pb))


class FakeHost(object):
    def __init__(self, mac, dpid, port, ipv4=""):
        self.mac = mac
        self.ipv4 = ipv4
        self.port = SimpleNamespace(dpid=dpid, port_no=port)


class FakeReq(object):
    """模拟 Ryu 的请求对象；``raw`` 用于构造非法 JSON，``query`` 是查询串。"""

    def __init__(self, obj=None, raw=None, query=""):
        if raw is not None:
            self.body = raw if isinstance(raw, bytes) else raw.encode("utf-8")
        elif obj is None:
            self.body = b""
        else:
            self.body = json.dumps(obj).encode("utf-8")
        self.query_string = query

    @property
    def json(self):
        return json.loads(self.body.decode("utf-8"))


# --------------------------------------------------------------------------
# 4×4 网格事件
# --------------------------------------------------------------------------
def grid_adjacency(rows=None, cols=None):
    rows = rows or config.GRID_ROWS
    cols = cols or config.GRID_COLS
    graph = {_sw_id(r, c): set() for r in range(rows) for c in range(cols)}
    for r in range(rows):
        for c in range(cols):
            node = _sw_id(r, c)
            if c + 1 < cols:
                right = _sw_id(r, c + 1)
                graph[node].add(right)
                graph[right].add(node)
            if r + 1 < rows:
                down = _sw_id(r + 1, c)
                graph[node].add(down)
                graph[down].add(node)
    return graph


def grid_port_map(graph):
    """交换机间链路的端口号：每台交换机按邻居编号分配 1..degree。"""
    port_map = {}
    for dpid, neighbors in graph.items():
        for index, nbr in enumerate(sorted(neighbors), start=1):
            port_map[(dpid, nbr)] = index
    return port_map


def load_grid(app, include_hosts=True):
    """按事件顺序把 4×4 网格灌进控制器状态。"""
    graph = grid_adjacency()
    port_map = grid_port_map(graph)

    # 交换机端口：交换机间链路端口 + 四角主机的接入端口
    host_ports = {}
    for name, (row, col) in config.HOST_POS.items():
        dpid = _sw_id(row, col)
        host_ports[name] = max(port_map[(dpid, nbr)]
                               for nbr in graph[dpid]) + 1

    for dpid in sorted(graph):
        ports = [port_map[(dpid, nbr)] for nbr in graph[dpid]]
        host_names = [name for name, (row, col) in config.HOST_POS.items()
                      if _sw_id(row, col) == dpid]
        if host_names:
            ports.append(host_ports[host_names[0]])
        ev = SimpleNamespace(switch=FakeSwitch(dpid, sorted(ports)))
        app.switch_enter_handler(ev)

    # LLDP 会分别报告两个方向；控制器只有收到双向才认为链路可靠。
    for a in sorted(graph):
        for b in sorted(graph[a]):
            if a >= b:
                continue
            app.link_add_handler(SimpleNamespace(link=FakeLink(
                a, port_map[(a, b)], b, port_map[(b, a)])))
            app.link_add_handler(SimpleNamespace(link=FakeLink(
                b, port_map[(b, a)], a, port_map[(a, b)])))

    if include_hosts:
        for name, (row, col) in config.HOST_POS.items():
            dpid = _sw_id(row, col)
            mac, ip = config.HOST_ADDR[name][1], config.HOST_ADDR[name][0]
            app.host_add_handler(SimpleNamespace(
                host=FakeHost(mac, dpid, host_ports[name], ip)))

    app._topo_settled = True
    return app


def make_app():
    """绕过 RyuApp.__init__ 构造一个只含内存状态的控制器。"""
    app = object.__new__(Project3Controller)
    app.logger = logging.getLogger("project3-test")
    app.logger.addHandler(logging.NullHandler())
    app.logger.propagate = False
    app._init_state()
    # 单元测试不启动 hub 协程，也不真的删流。
    app._schedule_report = lambda: None
    app._invalidate_installed_flows = lambda: None
    return app


def make_rest(app):
    ctl = Project3RestController.__new__(Project3RestController)
    ctl.p3 = app
    return ctl


def resp_json(resp):
    return resp.status_int, json.loads(resp.body.decode("utf-8"))
