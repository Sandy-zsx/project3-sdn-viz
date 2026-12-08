# -*- coding: utf-8 -*-
"""流量引擎控制端：``127.0.0.1:8090``（M4-04）。

端点
----
    POST /start   {"profile": "small", ...}  -> {ok, started, config}
    POST /stop                              -> {ok, stopped_flows, killed}
    GET  /status                            -> {ok, running, active_flows, ...}
    GET  /health                            -> {ok, running, active_flows}

只监听回环地址；Ryu 通过 ``/api/traffic/*`` 代理到这里。引擎离线时由 Ryu
返回 503，本服务不做 Mock，也不在收到请求时伪造流量。

单独运行本文件只用于冒烟（没有注入 Mininet 主机，``/start`` 会返回 400
``no_hosts``）；真实流量必须由 ``topo/run_project3.py`` 启动。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config  # noqa: E402
from traffic.engine import EngineError, TrafficEngine  # noqa: E402

MAX_BODY_BYTES = 1024 * 1024


class EngineRequestHandler(BaseHTTPRequestHandler):
    server_version = "Project3Traffic/1.0"

    @property
    def engine(self):
        return self.server.engine

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/status":
            self._send(200, self.engine.status())
        elif path == "/health":
            status = self.engine.status()
            self._send(200, {
                "ok": True,
                "running": status.get("running"),
                "active_flows": status.get("active_flows", 0),
            })
        else:
            self._send(404, {"ok": False, "error": "not_found",
                             "message": "未知路径：%s" % path})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            if path == "/start":
                body = self._read_json()
                payload = self.engine.start(body)
                payload = dict(payload)
                payload["ok"] = True
                self._send(200, payload)
            elif path == "/stop":
                payload = self.engine.stop()
                payload = dict(payload)
                payload["ok"] = True
                self._send(200, payload)
            else:
                self._send(404, {"ok": False, "error": "not_found",
                                 "message": "未知路径：%s" % path})
        except EngineError as exc:
            self._send(exc.status, {"ok": False, "error": exc.code,
                                    "message": exc.message})
        except ValueError as exc:
            self._send(400, {"ok": False, "error": "invalid_json",
                             "message": str(exc)})
        except Exception as exc:                             # noqa: BLE001
            self.engine.logger.exception("控制端请求失败：%s", path)
            self._send(500, {"ok": False, "error": "engine_internal_error",
                             "message": str(exc)})

    # ------------------------------------------------------------------
    # 辅助
    # ------------------------------------------------------------------
    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("Content-Length 非法")
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError("JSON 解析失败：%s" % exc)
        if not isinstance(body, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return body

    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # Ryu 代理 2s 超时后可能先断开；引擎侧继续完成清理即可。
            logging.getLogger("p3.traffic.http").debug(
                "客户端已断开，丢弃响应：%s", self.path)

    def log_message(self, fmt, *args):
        # 默认实现往 stderr 打访问日志，和引擎日志混在一起；降到 debug。
        logging.getLogger("p3.traffic.http").debug(
            "%s - %s", self.address_string(), fmt % args)


class EngineHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, engine, handler=None):
        self.engine = engine
        super(EngineHTTPServer, self).__init__(
            address, handler or EngineRequestHandler)

    def handle_error(self, request, client_address):
        """代理超时断开不是引擎故障，不打印 Python traceback。"""
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError)):
            logging.getLogger("p3.traffic.http").debug(
                "连接被对端关闭：%s", client_address)
            return
        super(EngineHTTPServer, self).handle_error(request, client_address)


def make_server(engine, host=None, port=None):
    """创建（但不启动）控制端。``port=0`` 时由内核分配，便于单测。"""
    address = (host or config.ENGINE_HOST,
               config.ENGINE_PORT if port is None else int(port))
    return EngineHTTPServer(address, engine)


def start_in_thread(engine, host=None, port=None, logger=None):
    """在后台线程启动控制端；返回 ``(server, thread)``。"""
    server = make_server(engine, host=host, port=port)
    thread = threading.Thread(
        target=server.serve_forever, name="p3-traffic-http", daemon=True)
    thread.start()
    (logger or logging.getLogger("p3.traffic.http")).info(
        "流量引擎控制端监听 %s:%d", *server.server_address[:2])
    return server, thread


def shutdown(server, thread=None):
    if server is None:
        return
    server.shutdown()
    server.server_close()
    if thread is not None and thread.is_alive():
        thread.join(timeout=2.0)


def _main(argv=None):
    parser = argparse.ArgumentParser(description="Project 3 流量引擎控制端")
    parser.add_argument("--host", default=config.ENGINE_HOST)
    parser.add_argument("--port", type=int, default=config.ENGINE_PORT)
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    engine = TrafficEngine({})
    server = make_server(engine, host=args.host, port=args.port)
    print("控制端已启动：http://%s:%d/status（没有主机，/start 会返回 400）"
          % server.server_address[:2])
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(_main())
