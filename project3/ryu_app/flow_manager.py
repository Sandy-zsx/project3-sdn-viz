# -*- coding: utf-8 -*-
"""流表构造、下发与精确删除（M3-01 ~ M3-04）。

分层
----
数据流（priority 200）
    cookie = ``COOKIE_DATA_BASE | seq``（seq 为 16 位流序号）；
    match  = ``eth_type=IPv4, ip_proto=UDP, ipv4_src, ipv4_dst,
    udp_dst(唯一), in_port``；每台交换机一条，动作 OUTPUT 到下一跳。

默认目的流（priority 100）
    cookie = ``COOKIE_DEFAULT_BASE | crc32(dst_ip)``；
    match  = ``eth_type=IPv4, ipv4_dst``；为每个目的主机、每台交换机预装
    一条 SPF 路径，承载 iperf2 的 TCP 控制连接和 ping。**不带 UDP 端口**，
    所以不会覆盖数据流；数据流优先级更高。

只删除本项目规则
----------------
- 数据流：``cookie`` 精确匹配 + ``cookie_mask=0xFFFFFFFF``；
- 默认流：``COOKIE_DEFAULT_BASE`` + ``COOKIE_MASK``；
- 永远不按空 cookie 删除，LLDP（cookie 0、priority 0xFFFF）和
  table-miss（cookie 0、priority 0）不会被碰到。

为什么每台交换机只装一条数据流
------------------------------
OpenFlow 规则按优先级和匹配域选择，同优先级、同匹配域的后下发规则会覆盖
前面的规则。数据流用唯一的 ``udp_dst`` 区分，并带 per-flow cookie，因此
同源同目的的不同流可以共存；恢复/删除时只按自己的 cookie 精确命中。
"""

from __future__ import annotations

import logging
import math
import zlib

import config
from ryu_app.algorithms import spf

DATA = "data"
DEFAULT = "default"
FOREIGN = "foreign"

ETH_TYPE_IP = 0x0800
IP_PROTO_UDP = 17


class FlowError(Exception):
    """流表规划/下发失败；``status`` 直接用做 REST 状态码。"""

    def __init__(self, code, message, status=500):
        super(FlowError, self).__init__(message)
        self.code = code
        self.message = message
        self.status = status


# --------------------------------------------------------------------------
# Cookie
# --------------------------------------------------------------------------
def data_cookie(flow_seq):
    """``seq -> 0x3B000000 | (seq & 0xFFFF)``。"""
    seq = int(flow_seq)
    if seq < 0:
        raise ValueError("flow_seq 不能为负：%r" % (flow_seq,))
    return config.COOKIE_DATA_BASE | (seq & 0xFFFF)


def default_cookie(dst_ip):
    """按目的 IP 生成稳定的默认流 cookie（同一目的在所有交换机上相同）。"""
    digest = zlib.crc32(str(dst_ip).encode("utf-8")) & 0xFFFF
    return config.COOKIE_DEFAULT_BASE | digest


def cookie_kind(cookie):
    """返回 ``data`` / ``default`` / ``foreign``。"""
    cookie = int(cookie)
    if cookie & config.COOKIE_MASK == config.COOKIE_DATA_BASE:
        return DATA
    if cookie & config.COOKIE_MASK == config.COOKIE_DEFAULT_BASE:
        return DEFAULT
    return FOREIGN


def parse_cookie(cookie):
    """解析 cookie：``{"cookie", "kind", "seq"/"hash", "value"}``。

    ``data`` 的 ``value`` 是 16 位流序号；``default`` 的 ``value`` 是
    目的 IP 的 CRC32 低 16 位。外部 cookie 返回 ``kind=foreign``、
    ``value=None``，调用方不得据此删流。
    """
    cookie = int(cookie)
    kind = cookie_kind(cookie)
    value = cookie & 0xFFFF
    result = {"cookie": cookie, "kind": kind}
    if kind == DATA:
        result["seq"] = value
        result["value"] = value
    elif kind == DEFAULT:
        result["hash"] = value
        result["value"] = value
    else:
        result["value"] = None
    return result


# --------------------------------------------------------------------------
# Match 构造
# --------------------------------------------------------------------------
def data_match(src_ip, dst_ip, udp_dst, in_port=None):
    """数据流 5 元组 + ``in_port``；字段齐全、值均为可 JSON 化类型。"""
    match = {
        "eth_type": ETH_TYPE_IP,
        "ip_proto": IP_PROTO_UDP,
        "ipv4_src": str(src_ip),
        "ipv4_dst": str(dst_ip),
        "udp_dst": int(udp_dst),
    }
    if in_port is not None:
        match["in_port"] = int(in_port)
    return match


def default_match(dst_ip):
    """默认目的流只匹配 IPv4 目的地址（TCP 控制、ping 等）。"""
    return {
        "eth_type": ETH_TYPE_IP,
        "ipv4_dst": str(dst_ip),
    }


def hard_timeout_for(duration_s):
    """``ceil(duration + 5)``，保证 iperf 结束前规则不被 idle 超时删掉。"""
    duration = float(duration_s)
    if duration <= 0:
        raise ValueError("duration_s 必须 > 0，收到 %r" % (duration_s,))
    return int(math.ceil(duration + config.FLOW_HARD_TIMEOUT_EXTRA_S))


# --------------------------------------------------------------------------
# FlowSpec
# --------------------------------------------------------------------------
class FlowRule(object):
    """一条待下发的 FlowMod（不依赖 Ryu，便于 FakeDatapath 单测）。"""

    __slots__ = ("dpid", "in_port", "out_port", "match", "cookie",
                 "priority", "hard_timeout", "role")

    def __init__(self, dpid, out_port, match, cookie, priority,
                 hard_timeout, in_port=None, role=DATA):
        self.dpid = int(dpid)
        self.in_port = None if in_port is None else int(in_port)
        self.out_port = int(out_port)
        self.match = dict(match)
        self.cookie = int(cookie)
        self.priority = int(priority)
        self.hard_timeout = int(hard_timeout)
        self.role = role

    def to_dict(self):
        return {
            "dpid": self.dpid,
            "in_port": self.in_port,
            "out_port": self.out_port,
            "match": dict(self.match),
            "cookie": self.cookie,
            "cookie_hex": "0x%08x" % self.cookie,
            "priority": self.priority,
            "hard_timeout": self.hard_timeout,
            "role": self.role,
        }

    def __repr__(self):
        return ("FlowRule(dp=%s, in=%s, out=%s, cookie=0x%08x, "
                "priority=%d, timeout=%d)"
                % (self.dpid, self.in_port, self.out_port, self.cookie,
                   self.priority, self.hard_timeout))


# --------------------------------------------------------------------------
# 流表管理器
# --------------------------------------------------------------------------
class FlowManager(object):
    def __init__(self, logger=None):
        self.logger = logger or logging.getLogger(__name__)
        self.installed_defaults = 0
        self.last_default_rules = []
        self.last_data_rules = []

    # ---------------------------------------------------------- 规划
    @staticmethod
    def plan_data_rules(path, src_ip, dst_ip, udp_dst, flow_seq,
                        duration_s, port_resolver):
        """把主机路径规划成每台交换机一条规则。

        ``path`` 形如 ``["h1", 1, 2, 16, "h4"]``；``port_resolver(dpid,
        neighbor)`` 返回该交换机通往 neighbor 的端口号，未知时返回 None。
        任何一跳端口未知都抛 :class:`FlowError`，绝不下发猜测式规则。
        """
        nodes = list(path)
        if len(nodes) < 2:
            raise FlowError("invalid_path", "路径至少需要两个节点", 400)
        switch_idx = [i for i, node in enumerate(nodes)
                      if isinstance(node, int)]
        if not switch_idx:
            raise FlowError("invalid_path", "路径中没有交换机", 400)
        if switch_idx != list(range(switch_idx[0], switch_idx[-1] + 1)):
            raise FlowError("invalid_path", "路径中的交换机不连续：%r" % nodes,
                            400)

        cookie = data_cookie(flow_seq)
        timeout = hard_timeout_for(duration_s)
        rules = []
        for idx in switch_idx:
            dpid = nodes[idx]
            if idx == 0 or idx == len(nodes) - 1:
                raise FlowError(
                    "invalid_path",
                    "路径两端必须是主机，当前 %r" % (nodes,), 400)
            prev_node, next_node = nodes[idx - 1], nodes[idx + 1]
            in_port = port_resolver(dpid, prev_node)
            out_port = port_resolver(dpid, next_node)
            if in_port is None or out_port is None:
                raise FlowError(
                    "port_unknown",
                    "交换机 s%d 到 %r/%r 的端口未知，拒绝下发"
                    % (dpid, prev_node, next_node), 503)
            rules.append(FlowRule(
                dpid=dpid, in_port=in_port, out_port=out_port,
                match=data_match(src_ip, dst_ip, udp_dst, in_port),
                cookie=cookie, priority=config.RULE_PRIORITY_DATA,
                hard_timeout=timeout, role=DATA))
        return rules

    @staticmethod
    def plan_default_rules(graph, hosts, port_resolver):
        """为每个目的主机、每台交换机规划 priority-100 的 SPF 目的流。

        ``hosts`` 是 ``[{name, ip, dpid, port}]``；缺 IP 或端口未知的主机
        会被跳过（记 warning），不生成猜测式规则。
        """
        rules = []
        for host in sorted(hosts, key=lambda item: str(item.get("name", ""))):
            ip = host.get("ip")
            dst_dpid = host.get("dpid")
            host_port = host.get("port")
            if not ip or dst_dpid is None or host_port is None:
                continue
            dst_dpid = int(dst_dpid)
            cookie = default_cookie(ip)
            for dpid in graph.switch_nodes():
                dpid = int(dpid)
                if dpid == dst_dpid:
                    out_port = int(host_port)
                else:
                    result = spf.spf_route(graph, dpid, dst_dpid)
                    if not result.ok or len(result.path) < 2:
                        continue
                    next_hop = result.path[1]
                    out_port = port_resolver(dpid, next_hop)
                if out_port is None:
                    continue
                rules.append(FlowRule(
                    dpid=dpid, out_port=out_port,
                    match=default_match(ip), cookie=cookie,
                    priority=config.RULE_PRIORITY_DEFAULT,
                    hard_timeout=config.DEFAULT_FLOW_HARD_TIMEOUT_S,
                    role=DEFAULT))
        return rules

    # ---------------------------------------------------------- 下发/删除
    @staticmethod
    def _check_datapaths(datapaths, dpids):
        missing = [dpid for dpid in sorted(set(dpids))
                   if dpid not in datapaths]
        if missing:
            raise FlowError(
                "datapath_unavailable",
                "交换机未接入控制器：%s" % ", ".join("s%d" % d for d in missing),
                503)

    @staticmethod
    def _send_add(datapath, rule):
        ofproto = datapath.ofproto
        parser = datapath.ofproto_parser
        actions = [parser.OFPActionOutput(rule.out_port)]
        inst = [parser.OFPInstructionActions(
            getattr(ofproto, "OFPIT_APPLY_ACTIONS", 4), actions)]
        mod = parser.OFPFlowMod(
            datapath=datapath,
            cookie=rule.cookie,
            cookie_mask=0,
            table_id=0,
            command=getattr(ofproto, "OFPFC_ADD", 0),
            idle_timeout=0,
            hard_timeout=rule.hard_timeout,
            priority=rule.priority,
            buffer_id=getattr(ofproto, "OFP_NO_BUFFER", 0xFFFFFFFF),
            out_port=getattr(ofproto, "OFPP_ANY", 0xFFFFFFFF),
            out_group=getattr(ofproto, "OFPG_ANY", 0xFFFFFFFF),
            match=parser.OFPMatch(**rule.match),
            instructions=inst)
        datapath.send_msg(mod)

    @staticmethod
    def _send_delete(datapaths, dpids, cookie, cookie_mask):
        sent = 0
        for dpid in sorted(set(dpids)):
            datapath = datapaths.get(dpid)
            if datapath is None:
                continue
            ofproto = datapath.ofproto
            parser = datapath.ofproto_parser
            mod = parser.OFPFlowMod(
                datapath=datapath,
                command=getattr(ofproto, "OFPFC_DELETE", 3),
                out_port=getattr(ofproto, "OFPP_ANY", 0xFFFFFFFF),
                out_group=getattr(ofproto, "OFPG_ANY", 0xFFFFFFFF),
                cookie=int(cookie),
                cookie_mask=int(cookie_mask),
                match=parser.OFPMatch())
            datapath.send_msg(mod)
            sent += 1
        return sent

    def install_data_rules(self, datapaths, rules):
        """先检查所有交换机在线，再统一下发；避免半条路径。返回条数。"""
        self._check_datapaths(datapaths, [rule.dpid for rule in rules])
        for rule in rules:
            self._send_add(datapaths[rule.dpid], rule)
        self.last_data_rules = list(rules)
        return len(rules)

    def delete_data_flow(self, datapaths, cookie, dpids=None):
        """按精确 cookie 删除一条数据流；返回发送了删除消息的交换机数。"""
        targets = dpids if dpids is not None else list(datapaths)
        return self._send_delete(datapaths, targets, cookie, 0xFFFFFFFF)

    def delete_default_flows(self, datapaths, dpids=None):
        """只删默认流（cookie base + mask），不碰数据流。"""
        targets = dpids if dpids is not None else list(datapaths)
        return self._send_delete(
            datapaths, targets, config.COOKIE_DEFAULT_BASE, config.COOKIE_MASK)

    def install_default_rules(self, datapaths, rules, delete_first=True):
        """替换默认目的流；``delete_first`` 只删 default cookie。"""
        dpids = [rule.dpid for rule in rules]
        self._check_datapaths(datapaths, dpids)
        if delete_first:
            self.delete_default_flows(datapaths)
        for rule in rules:
            self._send_add(datapaths[rule.dpid], rule)
        self.installed_defaults = len(rules)
        self.last_default_rules = list(rules)
        return len(rules)
