# -*- coding: utf-8 -*-
"""算法统一返回结构。

``path`` 同时包含主机端点（如 ``["h1", 1, 2, "h4"]``），方便流表模块直接
定位首尾接入端口；``switch_path`` 只保留交换机，用于跳数和日志展示。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ryu_app.graph import display_node


@dataclass
class PathResult(object):
    strategy: str
    src: object
    dst: object
    path: list = field(default_factory=list)
    cost: float = 0.0
    compute_ms: float = 0.0
    overcommit: bool = False
    max_utilization: float = 0.0
    reason: str = ""

    @property
    def ok(self):
        return bool(self.path) and not self.reason

    @property
    def switch_path(self):
        return [node for node in self.path if isinstance(node, int)]

    @property
    def hops(self):
        """交换机跳数：同交换机两台主机为 0 跳。"""
        return max(0, len(self.switch_path) - 1)

    @property
    def link_hops(self):
        """完整链路跳数，包含两条主机接入链路。"""
        return max(0, len(self.path) - 1)

    def display_path(self):
        return [display_node(node) for node in self.path]

    def display_switch_path(self):
        return [display_node(node) for node in self.switch_path]

    def to_dict(self):
        return {
            "ok": self.ok,
            "strategy": self.strategy,
            "src": display_node(self.src),
            "dst": display_node(self.dst),
            "path": self.display_path(),
            "switch_path": self.display_switch_path(),
            "hops": self.hops,
            "link_hops": self.link_hops,
            "cost": self.cost,
            "compute_ms": self.compute_ms,
            "overcommit": self.overcommit,
            "max_utilization": self.max_utilization,
            "reason": self.reason,
        }
