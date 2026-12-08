#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键启动 sdn-viz：P3 Ryu 控制器 + Mininet agent（含流量引擎）+ Flask。

用法：
    .venv/bin/python start_all.py                 # 默认 p3_grid4x4，自动 pingall
    .venv/bin/python start_all.py --open          # 起来后自动开浏览器
    .venv/bin/python start_all.py --no-pingall    # 不自动 pingall
    .venv/bin/python start_all.py --clean         # 启动前/退出后 sudo mn -c
    .venv/bin/python start_all.py --spec topology_specs/p3_dumbbell.json

P2 的 topo_discovery.py 已退役；P3 控制器负责算法、流表与利用率。
按 Ctrl+C 依次停止三个进程。
"""
import argparse
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import requests

import config

ROOT = Path(__file__).resolve().parent
RUN_DIR = ROOT / "run"
VENV_PY = ROOT / ".venv" / "bin" / "python"
# Mininet 装在系统 dist-packages 里，不在项目 venv；agent 只用标准库 + Mininet
AGENT_PY = "/usr/bin/python3"
RYU_MANAGER = "/opt/ryu-venv/bin/ryu-manager"
P3_CONTROLLER = "/home/lab/project3/ryu_app/project3_controller.py"
P3_OFP_PORT = 6653
P3_ENGINE_PORT = 8090
P3_HOSTS = "h1,h2,h3,h4"
DEFAULT_SPEC = ROOT / "topology_specs" / "p3_grid4x4.json"


# ------------------------------------------------------------------ 小工具
def log(msg):
    print("[start_all] %s" % msg, flush=True)


def port_busy(host, port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex((host, port)) == 0


def port_owner(port):
    try:
        out = subprocess.check_output(
            ["ss", "-ltnp", "sport", "=", ":%d" % port],
            text=True, stderr=subprocess.DEVNULL,
        )
        for line in out.splitlines()[1:]:
            if "pid=" in line:
                return line.strip()
    except (OSError, subprocess.CalledProcessError):
        pass
    return "未知进程"


LINK_LINE_RE = re.compile(r"\((?:h\d+|s\d+),\s*(?:h\d+|s\d+)\)")


def agent_progress(comp):
    """从 agent 日志粗略读出已建链路数，用于等待期间显示进度。"""
    try:
        text = comp.log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "已建 %d 条链路" % len(LINK_LINE_RE.findall(text))


def wait_http(url, timeout, proc=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc is not None and not proc.alive():
            return False
        try:
            resp = requests.get(url, timeout=1)
            if resp.ok:
                return True
        except (requests.RequestException, OSError):
            pass
        time.sleep(0.5)
    return False


# ------------------------------------------------------------------ 进程封装
class Component:
    def __init__(self, name, argv, log_name, stdin_file=None, sudo=False):
        self.name = name
        self.argv = argv
        self.sudo = sudo
        RUN_DIR.mkdir(parents=True, exist_ok=True)
        self.log_path = RUN_DIR / log_name
        self.log_file = open(self.log_path, "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            argv,
            cwd=str(ROOT),
            stdout=self.log_file,
            stderr=subprocess.STDOUT,
            stdin=stdin_file,
            start_new_session=True,
            text=True,
        )
        log("%s 已启动 pid=%d，日志 %s" % (name, self.proc.pid, self.log_path))

    def alive(self):
        return self.proc.poll() is None

    def tail(self, lines=20):
        try:
            data = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return "\n".join(data.splitlines()[-lines:])

    def _signal_group(self, sig):
        """给整个进程组发信号；root 进程组（agent）改用 sudo 发。"""
        try:
            os.killpg(self.proc.pid, sig)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
        if not self.sudo:
            return False
        target = ["kill", "-s", str(sig), "--", "-%d" % self.proc.pid]
        # 先试缓存的 sudo 时间戳（不弹窗）；过期再用 askpass 弹一次
        for prefix in (["sudo", "-n"], sudo_argv()):
            try:
                rc = subprocess.call(
                    prefix + target,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                continue
            if rc == 0:
                return True
        return False

    def stop(self, sig=signal.SIGINT, timeout=10):
        if not self.alive():
            return
        log("停止 %s ..." % self.name)
        self._signal_group(sig)
        try:
            self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            log("%s 未在 %ds 内退出，强制结束" % (self.name, timeout))
            self._signal_group(signal.SIGKILL)
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                log("%s 仍未退出，请手动执行：sudo pkill -f mininet_agent.py"
                    % self.name)
        finally:
            self.log_file.close()


# ------------------------------------------------------------------ 启动逻辑
def check_prereqs(args):
    problems = []
    if not VENV_PY.exists():
        problems.append("缺少 %s（先 python3 -m venv .venv && .venv/bin/pip install -r requirements.txt）" % VENV_PY)
    try:
        subprocess.run([AGENT_PY, "-c", "import mininet"], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        problems.append("%s 无法 import mininet（Mininet 需装在系统 Python 中）"
                        % AGENT_PY)
    if not Path(RYU_MANAGER).exists():
        problems.append("找不到 %s" % RYU_MANAGER)
    if not Path(P3_CONTROLLER).exists():
        problems.append("找不到 P3 控制器 %s" % P3_CONTROLLER)

    for port, label in (
            (args.port, "Flask"), (8080, "P3 Ryu"), (8090, "P3 engine"),
            (9000, "agent"), (P3_OFP_PORT, "P3 OpenFlow")):
        if port_busy("127.0.0.1", port):
            problems.append("端口 %d（%s）已被占用：%s" % (port, label, port_owner(port)))
    if problems:
        log("启动中止：")
        for item in problems:
            print("  - " + item, flush=True)
        sys.exit(1)


ASKPASS_CANDIDATES = ("zenity", "ssh-askpass", "ksshaskpass", "x11-ssh-askpass")


def setup_askpass():
    """准备 SUDO_ASKPASS 助手，返回路径；没有可用助手时返回 None。

    密码只在图形弹窗里由用户输入，start_all 不读取、不保存、不转发密码。
    """
    env = os.environ.get("SUDO_ASKPASS")
    if env and os.access(env, os.X_OK):
        return env

    helper = None
    for name in ASKPASS_CANDIDATES:
        found = shutil.which(name)
        if found:
            helper = found
            break
    if not helper:
        return None

    # 这些助手都需要图形会话；没有 DISPLAY 时装了也弹不出来
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None

    # zenity 需要 --password 参数，用一个极小的包装脚本适配 askpass 协议
    if Path(helper).name == "zenity":
        RUN_DIR.mkdir(parents=True, exist_ok=True)
        wrapper = RUN_DIR / "askpass.sh"
        wrapper.write_text(
            '#!/bin/sh\n'
            'exec zenity --password '
            '--title="sdn-viz：Mininet 需要 sudo 密码"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o700)
        helper = str(wrapper)

    os.environ["SUDO_ASKPASS"] = helper
    return helper


def sudo_argv():
    """统一的 sudo 前缀；有 askpass 时用 -A（子进程没有终端也能认证）。"""
    return ["sudo", "-A"] if os.environ.get("SUDO_ASKPASS") else ["sudo"]


def sudo_refresh():
    log("请求 sudo 权限（Mininet 需要 root）...")
    helper = setup_askpass()
    if not helper:
        log("找不到可用的图形 askpass（zenity / ssh-askpass），而 Mininet 代理")
        log("需要 root，且它没有终端可以输入密码。请二选一：")
        log("  1) sudo apt install zenity，然后重新运行")
        log("  2) 设置 SUDO_ASKPASS=/path/to/askpass 后重新运行")
        sys.exit(1)

    # 在没有 tty 的会话里预授权：sudo 会把时间戳按 ppid 记录，
    # 随后 agent 子进程（同样没有 tty、同一父进程）可直接复用，只弹一次框。
    rc = subprocess.call(
        sudo_argv() + ["-v"],
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    if rc != 0:
        log("sudo 认证失败（askpass: %s），无法启动 Mininet 代理" % helper)
        log("如果没看到密码弹窗，请在图形桌面会话里运行，或检查 SUDO_ASKPASS")
        sys.exit(1)
    log("sudo 认证通过（密码只通过图形弹窗输入）")


def build_agent_argv(args):
    spec = args.spec
    if not spec or not Path(spec).exists():
        log("spec 不存在：%s；请用 --spec 指定拓扑文件库内的 JSON" % spec)
        sys.exit(1)
    return sudo_argv() + [
        AGENT_PY, str(ROOT / "mininet_agent.py"), "--no-cli",
        "--spec", str(spec),
        "--controller-port", str(P3_OFP_PORT),
        "--ryu-rest", "http://127.0.0.1:8080",
        "--p3-engine-port", str(P3_ENGINE_PORT),
        "--p3-hosts", P3_HOSTS,
    ]


def run_pingall(agent_url, duration=6):
    try:
        resp = requests.post(
            agent_url + "/pingall",
            json={"count": 1, "interval": 0.2, "duration": duration, "parallel": 4},
            timeout=5,
        )
        if resp.ok:
            log("已触发 pingall（%ds），用于让 Ryu 发现主机" % duration)
            return
        log("pingall 触发失败：HTTP %d" % resp.status_code)
    except requests.RequestException as exc:
        log("pingall 触发失败：%s" % exc)


def main():
    parser = argparse.ArgumentParser(description="一键启动 sdn-viz")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default=config.HOST,
                        help="Flask 监听地址（默认 0.0.0.0，宿主机可访问；"
                             "127.0.0.1 为仅本机）")
    parser.add_argument("--spec", default=str(DEFAULT_SPEC),
                        help="拓扑 spec（默认 p3_grid4x4.json）")
    parser.add_argument("--no-pingall", action="store_true")
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--clean", dest="clean", action="store_true", default=True,
                        help="启动前 sudo mn -c 清理残留（默认开启，保留兼容）")
    parser.add_argument("--no-clean", dest="clean", action="store_false",
                        help="跳过 sudo mn -c")
    parser.add_argument("--ready-timeout", type=int, default=180,
                        help="等待 Ryu/agent 就绪的秒数（默认 180；"
                             "虚拟机负载高时构网要一两分钟）")
    args = parser.parse_args()

    log(config.ai_summary())
    check_prereqs(args)
    sudo_refresh()
    if args.clean:
        log("sudo mn -c 清理残留 ...")
        subprocess.call(sudo_argv() + ["mn", "-c"])

    # Flask 与应用后的 spec 落盘都指向同一份文件；子进程继承这个环境变量
    os.environ["SDNVIZ_SPEC"] = args.spec

    components = []
    try:
        ryu = Component(
            "Ryu",
            [RYU_MANAGER, "--observe-links", "ryu.app.ofctl_rest",
             P3_CONTROLLER],
            "ryu.log",
            stdin_file=subprocess.DEVNULL,
        )
        components.append(ryu)

        agent = Component("agent", build_agent_argv(args), "agent.log",
                          stdin_file=subprocess.DEVNULL, sudo=True)
        components.append(agent)

        flask = Component(
            "Flask",
            [str(VENV_PY), str(ROOT / "app.py"),
             "--port", str(args.port), "--host", args.host],
            "flask.log",
            stdin_file=subprocess.DEVNULL,
        )
        components.append(flask)

        health_url = "http://127.0.0.1:%d/api/health" % args.port
        log("等待 Flask /api/health ...")
        if not wait_http(health_url, 30, flask):
            log("Flask 未就绪，日志：\n%s" % flask.tail(40))
            sys.exit(1)

        log("等待 P3 Ryu / agent / 流量引擎（最长 %ds；高负载虚拟机构网可能要一两分钟）..."
            % args.ready_timeout)
        deadline = time.time() + args.ready_timeout
        started = time.time()
        next_note = started + 10
        ok = False
        while time.time() < deadline:
            if not (ryu.alive() and agent.alive()):
                break
            try:
                data = requests.get(health_url, timeout=2).json()
            except (requests.RequestException, ValueError):
                data = {}
            ryu_ok = bool(data.get("ryu", {}).get("online"))
            agent_ok = bool(data.get("agent", {}).get("online"))
            p3 = data.get("p3") or {}
            p3_ok = bool(p3.get("online")) and bool(p3.get("topology_ready"))
            engine = data.get("engine") or {}
            agent_engine = (data.get("agent") or {}).get("p3_traffic") or {}
            engine_ok = bool(engine.get("online")) and bool(
                engine.get("ready", agent_engine.get("ready")))
            if ryu_ok and agent_ok and p3_ok and engine_ok:
                ok = True
                break
            now = time.time()
            if now >= next_note:
                next_note = now + 10
                log("  等待中 %ds：P3 %s / agent %s / engine %s / 拓扑 %s%s"
                    % (int(now - started),
                       "就绪" if ryu_ok else "未就绪",
                       "就绪" if agent_ok else "未就绪",
                       "就绪" if engine_ok else "未就绪",
                       "就绪" if p3_ok else "未就绪",
                       ("（%s）" % agent_progress(agent)) if agent.alive() else ""))
            time.sleep(1)
        if not ok:
            if not ryu.alive():
                log("P3 Ryu 已退出（code=%s），日志：\n%s"
                    % (ryu.proc.returncode, ryu.tail(40)))
            elif not agent.alive():
                log("agent 已退出（code=%s），日志：\n%s"
                    % (agent.proc.returncode, agent.tail(40)))
            else:
                log("P3 / agent / engine 在 %ds 内仍未就绪（%s），最后日志：\n%s"
                    % (args.ready_timeout, agent_progress(agent), agent.tail(20)))
            log("排查：run/agent.log 与 run/ryu.log；若上次异常退出留下 veth/OVS，"
                "先 sudo mn -c 再重试（默认已自动清理）")
            sys.exit(1)

        if not args.no_pingall:
            run_pingall("http://127.0.0.1:9000")

        local_url = "http://127.0.0.1:%d/" % args.port
        lan_ip = config.detect_lan_ip()
        print("", flush=True)
        if args.host in ("0.0.0.0", "::"):
            if lan_ip:
                print("✅ 环境已就绪，请在宿主机浏览器访问 "
                      "http://%s:%d" % (lan_ip, args.port), flush=True)
            else:
                print("✅ 环境已就绪，但未检测到局域网地址；本机访问 %s"
                      % local_url, flush=True)
            log("本机访问：%s" % local_url)
            log("提示：虚拟机网络为 NAT 时，需在虚拟机软件里把 %d 端口转发到本机；"
                "桥接模式可直接访问" % args.port)
            log("提示：若启用了 ufw/firewalld，需放行 %d（"
                "sudo ufw allow %d/tcp）" % (args.port, args.port))
            log("注意：监听 0.0.0.0 会把 /api/* 暴露到局域网，"
                "只在宿主-虚拟机隔离网络里使用；--host 127.0.0.1 可收回")
        else:
            log("就绪（仅本机）：%s" % local_url)
        log("改过前端普通刷新即可（静态资源带 ?v= 版本号）")
        log("按 Ctrl+C 停止全部进程")
        if args.open:
            threading.Timer(0.5, lambda: webbrowser.open(local_url)).start()

        # 守护：任一进程退出就整体收尾
        while True:
            for comp in components:
                if not comp.alive():
                    log("%s 意外退出（code=%s），日志：\n%s"
                        % (comp.name, comp.proc.returncode, comp.tail(40)))
                    return 1
            time.sleep(1)

    except KeyboardInterrupt:
        log("收到 Ctrl+C，正在收尾 ...")
        return 0
    finally:
        # engine 在 agent 内：先停 agent（engine.stop → net.stop），再 Ryu，最后 Flask
        for name in ("agent", "Ryu", "Flask"):
            for comp in components:
                if comp.name == name:
                    comp.stop()
        for comp in components:
            if comp.name not in ("agent", "Ryu", "Flask"):
                comp.stop()
        if args.clean:
            log("sudo mn -c 清理残留 ...")
            subprocess.call(sudo_argv() + ["mn", "-c"])
        log("已停止")


if __name__ == "__main__":
    sys.exit(main())
