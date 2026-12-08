#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Project 3 环境自检。

检查项
------
- Python 解释器与版本（Ryu 与 Mininet/流量引擎必须同一个解释器）；
- Ryu 版本（应为 4.34）；
- Mininet 是否可导入（venv 需要 ``/usr/lib/python3/dist-packages``）；
- iperf 版本（应为 2.1.5，项目使用 iperf2 语法）；
- psutil（可选；未安装时流量引擎使用纯 ``Popen`` 兜底）；
- Open vSwitch / ``mn`` / ``sudo`` 是否可用；
- ``config.py`` 能否导入、默认 profile 是什么。

退出码
------
0：关键项（Ryu / Mininet / iperf / config）全部通过；
1：关键项缺失。psutil、OVS、sudo 只告警，不影响退出码。
"""

from __future__ import annotations

import importlib.metadata as metadata
import os
import re
import shutil
import subprocess
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

DIST_PACKAGES = "/usr/lib/python3/dist-packages"
IPERF_BIN = "/usr/bin/iperf"

OK = "OK"
WARN = "WARN"
FAIL = "FAIL"


def _run(cmd, timeout=5):
    """执行命令，返回 ``(returncode, 输出文本)``；找不到命令返回 127。"""
    try:
        proc = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=timeout)
        return proc.returncode, (proc.stdout or "").strip()
    except FileNotFoundError:
        return 127, "command not found"
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except OSError as exc:
        return 1, str(exc)


def _dist_version(name):
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def check_python():
    version = "%d.%d.%d" % sys.version_info[:3]
    managed = bool(getattr(sys, "real_prefix", None) or
                   getattr(sys, "base_prefix", sys.prefix) != sys.prefix)
    detail = "venv" if managed else "system/base"
    return OK, "Python %s (%s) %s" % (version, detail, sys.executable)


def check_ryu():
    version = _dist_version("ryu")
    if version:
        return OK, "ryu %s" % version
    code, out = _run(["ryu-manager", "--version"])
    if code == 0 and out:
        return OK, out.splitlines()[0]
    return FAIL, "ryu 未安装（期望 4.34）"


def check_mininet():
    try:
        import mininet  # noqa: F401
        return OK, "mininet import OK (%s)" % mininet.__file__
    except ImportError:
        pass

    if DIST_PACKAGES not in sys.path:
        sys.path.append(DIST_PACKAGES)
    try:
        import mininet  # noqa: F401
        version = _dist_version("mininet") or "unknown"
        return OK, ("mininet import OK (%s, 通过 PYTHONPATH=%s)"
                    % (version, DIST_PACKAGES))
    except ImportError as exc:
        return FAIL, ("mininet import 失败：%s（请设置 PYTHONPATH=%s）"
                      % (exc, DIST_PACKAGES))


def check_iperf():
    if not os.path.exists(IPERF_BIN):
        return FAIL, "%s 不存在" % IPERF_BIN
    # iperf 2.1.5 的 --version/-v 会打印版本但退出码为 1，不能用退出码判断。
    code, out = _run([IPERF_BIN, "--version"])
    match = re.search(r"iperf version ([\w.\-]+)", out)
    if match:
        return OK, "iperf %s (%s)" % (match.group(1), IPERF_BIN)
    if code != 0:
        return FAIL, "%s --version 失败：%s" % (IPERF_BIN, out)
    return FAIL, "%s 未输出可识别的版本号：%s" % (IPERF_BIN, out)


def check_psutil():
    version = _dist_version("psutil")
    if version:
        return OK, "psutil %s" % version
    return WARN, "psutil 未安装（纯 Popen 兜底）"


def check_ovs():
    if not shutil.which("ovs-vsctl"):
        return WARN, "ovs-vsctl 不存在（现场测试需要 Open vSwitch）"
    code, out = _run(["ovs-vsctl", "--version"])
    if code != 0:
        return WARN, out
    return OK, out.splitlines()[0]


def check_mn():
    if not shutil.which("mn"):
        return WARN, "mn 不存在（现场测试需要 Mininet）"
    code, out = _run(["mn", "--version"])
    if code != 0:
        return WARN, out
    return OK, "Mininet %s" % out.splitlines()[0]


def check_sudo():
    if not shutil.which("sudo"):
        return WARN, "sudo 不存在（无法运行 mn -c / OVS / TCLink）"
    code, _out = _run(["sudo", "-n", "true"])
    if code == 0:
        return OK, "sudo 存在且免密"
    return OK, "sudo 存在；需要交互密码（mn -c / OVS / TCLink 会提示）"


def check_config():
    try:
        import config
    except Exception as exc:  # pragma: no cover - 配置损坏时才会触发
        return FAIL, "config.py 导入失败：%s" % exc
    profile = config.get_profile(config.DEFAULT_PROFILE)
    return OK, ("默认 profile=%s capacity=%sMbps rate=%s duration=%.1fs "
                "interarrival=%.1fs max_flows=%d"
                % (profile["name"], profile["link_capacity_mbps"],
                   profile["flow_rate_mbps"], profile["mean_duration_s"],
                   profile["mean_interarrival_s"],
                   profile["max_concurrent_flows"]))


def main():
    checks = [
        ("python", check_python, True),
        ("ryu", check_ryu, True),
        ("mininet", check_mininet, True),
        ("iperf", check_iperf, True),
        ("psutil", check_psutil, False),
        ("config", check_config, True),
        ("openvswitch", check_ovs, False),
        ("mininet-cli", check_mn, False),
        ("sudo", check_sudo, False),
    ]

    print("=== Project 3 环境自检 ===")
    critical_failed = False
    warnings = 0
    for name, func, critical in checks:
        try:
            status, detail = func()
        except Exception as exc:  # 任何检查都不应让脚本崩溃
            status, detail = FAIL, "检查异常：%s" % exc
        print("[%-4s] %-12s %s" % (status, name, detail))
        if status == FAIL and critical:
            critical_failed = True
        if status == WARN:
            warnings += 1

    print("---")
    if critical_failed:
        print("结论：关键依赖缺失，退出码 1")
        return 1
    print("结论：关键依赖齐全（警告 %d 项），退出码 0" % warnings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
