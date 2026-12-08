#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M1 现场验收：对运行中的 Ryu 检查 16/24/4/4 拓扑形状与错误码。

只读 HTTP，不需要 root；在 Mininet 已经启动、控制器日志出现
“拓扑已静默”之后运行::

    python3 scripts/verify_m1_api.py
    python3 scripts/verify_m1_api.py --wait 60

退出码 0 = 全部通过；1 = 拓扑未达到预期或断言失败。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

EXPECTED_NODES = 16
EXPECTED_SWITCH_LINKS = 24
EXPECTED_HOST_LINKS = 4
EXPECTED_HOSTS = 4


class CheckError(Exception):
    pass


def get_json(base, path, timeout, method="GET", body=None):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data,
                                 headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {"raw": raw}
        return exc.code, payload
    except (urllib.error.URLError, OSError) as exc:
        raise CheckError("Ryu 不可达（%s）：%s" % (base, exc))


def fetch_topology(base, timeout):
    status, body = get_json(base, "/api/topology", timeout)
    if status != 200 or not body.get("ok"):
        raise CheckError("/api/topology HTTP %s: %s" % (status, body))
    return body


def shape(body):
    nodes = body.get("nodes", [])
    links = body.get("links", [])
    hosts = body.get("hosts", [])
    switch_links = [l for l in links if l.get("type") == "switch"]
    host_links = [l for l in links if l.get("type") == "host"]
    return nodes, switch_links, host_links, hosts


def describe(body):
    nodes, sw, hl, hosts = shape(body)
    meta = body.get("meta", {})
    return ("nodes=%d switch_links=%d host_links=%d hosts=%d "
            "settled=%s flood_ready=%s" % (
                len(nodes), len(sw), len(hl), len(hosts),
                meta.get("topo_settled"), meta.get("flood_ready")))


def wait_ready(base, timeout, interval=1.0):
    deadline = time.monotonic() + timeout
    last = None
    while True:
        try:
            body = fetch_topology(base, 5)
            last = body
            nodes, sw, hl, hosts = shape(body)
            meta = body.get("meta", {})
            if (len(nodes) == EXPECTED_NODES
                    and len(sw) == EXPECTED_SWITCH_LINKS
                    and len(hl) == EXPECTED_HOST_LINKS
                    and len(hosts) == EXPECTED_HOSTS
                    and meta.get("topo_settled") is True):
                return body
        except CheckError:
            last = None
        if time.monotonic() >= deadline:
            detail = describe(last) if last else "还没有收到 /api/topology 响应"
            raise CheckError("等待拓扑超时（%ss）：%s" % (timeout, detail))
        time.sleep(interval)


def require(cond, message):
    if not cond:
        raise CheckError(message)


def check_unified(body):
    nodes, sw, hl, hosts = shape(body)
    require(len(nodes) == EXPECTED_NODES,
            "nodes=%d，期望 %d" % (len(nodes), EXPECTED_NODES))
    require(len(sw) == EXPECTED_SWITCH_LINKS,
            "交换机链路=%d，期望 %d" % (len(sw), EXPECTED_SWITCH_LINKS))
    require(len(hl) == EXPECTED_HOST_LINKS,
            "主机接入链路=%d，期望 %d" % (len(hl), EXPECTED_HOST_LINKS))
    require(len(hosts) == EXPECTED_HOSTS,
            "hosts=%d，期望 %d" % (len(hosts), EXPECTED_HOSTS))

    meta = body["meta"]
    require(meta.get("n_switches") == EXPECTED_NODES, "meta.n_switches 不对")
    require(meta.get("n_switch_links") == EXPECTED_SWITCH_LINKS,
            "meta.n_switch_links 不对")
    require(meta.get("n_hosts") == EXPECTED_HOSTS, "meta.n_hosts 不对")
    require(meta.get("n_host_links") == EXPECTED_HOST_LINKS,
            "meta.n_host_links 不对")
    require(meta.get("strategy") == "spf", "meta.strategy 不是 spf")
    require(meta.get("active_flows") == 0, "meta.active_flows 初始不是 0")

    for node in nodes:
        require(isinstance(node.get("id"), str), "node.id 不是字符串: %r" % node)
        require(isinstance(node.get("name"), str),
                "node.name 不是字符串: %r" % node)
        for port in node.get("ports", []):
            require(isinstance(port, str), "node.port 不是字符串: %r" % node)
    for link in sw + hl:
        require(isinstance(link.get("id"), str), "link.id 不是字符串: %r" % link)
        require(isinstance(link.get("src_port"), str),
                "link.src_port 不是字符串: %r" % link)
        require(isinstance(link.get("dst_port"), str),
                "link.dst_port 不是字符串: %r" % link)
        require(link.get("capacity_mbps") == 10,
                "small profile 链路容量不是 10: %r" % link)
        require(link.get("utilization") == 0.0,
                "M1 初始利用率不是 0.0: %r" % link)
        require(link.get("status") == "up", "link.status 不是 up: %r" % link)
    for host in hosts:
        require(isinstance(host.get("id"), str), "host.id 不是字符串: %r" % host)
        require(isinstance(host.get("port"), str),
                "host.port 不是字符串: %r" % host)
        require(isinstance(host.get("switch"), str),
                "host.switch 不是字符串: %r" % host)


def check_compat(base, timeout):
    status, body = get_json(base, "/topology", timeout)
    require(status == 200, "/topology HTTP %s" % status)
    require(len(body.get("switches", [])) == EXPECTED_NODES,
            "/topology switches 数量不对")
    require(len(body.get("links", [])) == EXPECTED_SWITCH_LINKS,
            "/topology links 数量不对")
    require(len(body.get("hosts", [])) == EXPECTED_HOSTS,
            "/topology hosts 数量不对")
    summary = body.get("summary", {})
    require(summary.get("n_switches") == EXPECTED_NODES, "summary.n_switches 不对")
    require(summary.get("n_switch_links") == EXPECTED_SWITCH_LINKS,
            "summary.n_switch_links 不对")
    require(summary.get("n_hosts") == EXPECTED_HOSTS, "summary.n_hosts 不对")
    require(summary.get("n_host_links") == EXPECTED_HOST_LINKS,
            "summary.n_host_links 不对")
    for link in body.get("links", []):
        require("utilization" in link and "weight" in link
                and "capacity_mbps" in link,
                "/topology link 缺 weight/utilization/capacity_mbps")
    require(body["links"][0]["utilization"] == 0.0,
            "/topology 初始 utilization 不是 0.0")


def check_health_and_route(base, timeout):
    status, body = get_json(base, "/api/health", timeout)
    require(status == 200, "/api/health HTTP %s" % status)
    require(body.get("controller") == "project3", "health.controller 不对")
    require(body.get("strategy") == "spf", "health.strategy 不对")

    status, body = get_json(base, "/api/algo/status", timeout)
    require(status == 200, "/api/algo/status HTTP %s" % status)
    require(body.get("strategy") == "spf", "algo.strategy 不对")
    require(body.get("available_strategies") == ["spf", "mst", "custom"],
            "available_strategies 不对")

    status, body = get_json(base, "/api/route", timeout, method="POST",
                            body={"src": "h1", "dst": "h4"})
    if status == 501:
        # M1 骨架阶段：只做前置校验。
        require(body.get("ok") is False, "错误体 ok 不是 false")
        require(body.get("error") == "route_not_implemented",
                "错误码不是 route_not_implemented: %s" % body)
    else:
        # M3 之后该接口会真正下发流；检查成功形状并立刻删除，避免残留。
        require(status == 200, "/api/route 期望 200/501，实际 %s: %s"
                % (status, body))
        require(body.get("ok") is True and body.get("flows_installed"),
                "/api/route 成功响应不完整：%s" % body)
        flow_id = body.get("flow_id")
        if flow_id:
            get_json(base, "/api/route/%s" % flow_id, timeout, method="DELETE")

    status, body = get_json(base, "/api/route", timeout, method="POST",
                            body={"src": "h9", "dst": "h4"})
    require(status == 404, "未知主机期望 404，实际 %s: %s" % (status, body))
    require(body.get("error") == "host_not_found", "错误码不是 host_not_found")

    # 409 flow_exists 需要先有 active_flows，M1 的 /api/route 只做前置校验，
    # 无法通过 REST 注入活跃流；该分支由 tests/test_api.py 单测覆盖。


def main(argv=None):
    parser = argparse.ArgumentParser(description="M1 现场验收检查")
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--wait", type=float, default=60.0,
                        help="等待 16/24/4/4 且拓扑静默的最长秒数")
    args = parser.parse_args(argv)

    try:
        body = wait_ready(args.base, args.wait)
        print("PASS 拓扑就绪：%s" % describe(body))
        check_unified(body)
        print("PASS /api/topology：16 节点 / 24 交换机链路 / "
              "4 主机接入链路 / 4 主机，id/name/port 均为字符串")
        check_compat(args.base, args.timeout)
        print("PASS /topology：P2 兼容字段与 summary 计数正确")
        check_health_and_route(args.base, args.timeout)
        print("PASS /api/health、/api/algo/status、/api/route 状态码与错误体")
    except CheckError as exc:
        print("FAIL：%s" % exc, file=sys.stderr)
        return 1
    print("ALL M1 LIVE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
