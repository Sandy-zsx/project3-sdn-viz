#!/usr/bin/env python3
"""静态页面 + 两个上游的反向代理。

浏览器不能跨域直连 Ryu，也不应该直连 Mininet 控制代理。这个脚本把三样东西
放在同一个源下：

    http://localhost:8000/*          静态文件（页面、vis-network.min.js）
    http://localhost:8000/stats/...  → Ryu  http://localhost:8080
    http://localhost:8000/topology   → Ryu（topo_discovery.py）
    http://localhost:8000/paths/...  → Ryu（路径计算，接口就绪后自动生效）
    http://localhost:8000/api/...    → Mininet 控制代理 http://127.0.0.1:9000

支持 GET / HEAD / POST / DELETE，并转发请求体（清理流表和 ping 都要用）。
顺带保留原来的三件事：
  * 上游超时 / 连不上时返回干净的 JSON 错误，而不是一坨 traceback
  * 线程版 server，一个卡住的上游请求不会把整个页面拖死
  * 代理响应标记 no-store，轮询不会拿到浏览器的缓存

用法：
    python3 serve.py [监听端口] [Ryu 地址]
    python3 serve.py 8000 http://localhost:8080

Mininet 控制代理地址默认取环境变量：
    MININET_AGENT=http://127.0.0.1:9000 python3 serve.py
"""

import json
import os
import socket
import sys
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM = "http://localhost:8080"
AGENT = os.environ.get("MININET_AGENT", "http://127.0.0.1:9000").rstrip("/")
PORT = 8000
RYU_TIMEOUT = 5.0
# 单次 ping 可以带自定义包数/间隔，页面会把预计耗时限制在 55s 以内，
# 这里留到 60s；持续的 ping / PingAll / UDP 任务都是立刻返回 job_id，不受影响。
AGENT_TIMEOUT = 60.0
MAX_BODY = 1024 * 1024

# 页面和 vis-network.min.js 所在目录。
# 取脚本自身所在目录（而不是当前工作目录），所以：
#   - 不必先 cd 过去再跑
#   - 整个文件夹搬到任何位置都能直接用（别把三个文件拆开）
# 用 realpath 是为了：即使 serve.py 本身被软链接到别处，也仍指向真正的资源目录。
ROOT = os.path.dirname(os.path.realpath(__file__))


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    # 这些路径属于控制器 REST，不能交给静态文件处理器。
    # /topology、/links、/hosts、/check 来自 project2/ryu_app/topo_discovery.py；
    # /v1.0/topology/* 是 Ryu 自带 rest_topology 的兼容路径；
    # /paths/* 是 topo_discovery.py 的路径计算/下发接口。
    def should_proxy_ryu(self):
        path = self.path.split("?", 1)[0]
        return (
            path.startswith("/stats/")
            or path.startswith("/v1.0/topology/")
            or path == "/topology"
            or path.startswith("/topology/")
            or path in ("/links", "/hosts", "/check")
            or path == "/paths"
            or path.startswith("/paths/")
        )

    def should_proxy_agent(self):
        path = self.path.split("?", 1)[0]
        return path == "/api" or path.startswith("/api/")

    def do_GET(self):
        if self.should_proxy_ryu():
            self.proxy(UPSTREAM + self.path, RYU_TIMEOUT)
        elif self.should_proxy_agent():
            self.proxy_agent()
        else:
            super().do_GET()

    # 只实现 do_GET 的话，HEAD 会落到静态文件处理器上，对 /stats/... 回一个
    # 莫名其妙的 404 File not found（curl -I、健康检查都会踩到）
    def do_HEAD(self):
        if self.should_proxy_ryu():
            self.proxy(UPSTREAM + self.path, RYU_TIMEOUT, head=True)
        elif self.should_proxy_agent():
            self.proxy_agent(head=True)
        else:
            super().do_HEAD()

    def do_POST(self):
        if self.should_proxy_ryu():
            body = self.read_body()
            if body is not None:
                self.proxy(UPSTREAM + self.path, RYU_TIMEOUT, body=body)
        elif self.should_proxy_agent():
            body = self.read_body()
            if body is not None:
                self.proxy_agent(body=body)
        else:
            self.fail(405, "不支持向静态路径 POST：%s" % self.path)

    def do_DELETE(self):
        if self.should_proxy_ryu():
            body = self.read_body()
            if body is not None:
                self.proxy(UPSTREAM + self.path, RYU_TIMEOUT, body=body)
        elif self.should_proxy_agent():
            self.proxy_agent(body=self.read_body())
        else:
            self.fail(405, "不支持向静态路径 DELETE：%s" % self.path)

    def read_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.fail(400, "Content-Length 不是整数")
            return None
        if length < 0 or length > MAX_BODY:
            self.fail(413, "请求体超过 %d 字节" % MAX_BODY)
            return None
        return self.rfile.read(length) if length else b""

    def proxy_agent(self, head=False, body=None):
        path = self.path.split("?", 1)[0]
        rest = path[4:] or "/"  # 去掉 /api 前缀
        query = self.path[len(path):]
        url = AGENT + rest + query
        self.proxy(url, AGENT_TIMEOUT, head=head, body=body,
                   label="Mininet 控制代理",
                   hint="Mininet 控制代理未启动：另开终端 sudo python3 mininet_agent.py")

    def proxy(self, url, timeout, head=False, body=None, label="Ryu", hint=None):
        upstream = url.split("/", 3)[:3]
        upstream = "/".join(upstream)  # 只用于错误信息，例如 http://localhost:8080
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = self.headers.get(
                "Content-Type", "application/json"
            )
        req = urllib.request.Request(
            url, data=body, headers=headers, method=None if body is None else self.command
        )
        if head:
            req.method = "HEAD"
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                payload, ctype, status = (
                    r.read(),
                    r.headers.get("Content-Type", "application/json"),
                    r.status,
                )
        except urllib.error.HTTPError as e:
            # 上游明确回了错误码（比如未知 dpid 的 404），原样透传，不要伪装成网关故障
            payload, ctype, status = (
                e.read(),
                e.headers.get("Content-Type", "application/json"),
                e.code,
            )
        except (socket.timeout, TimeoutError):
            self.fail(504, "上游 %s 超时（>%.1fs），可能卡住了" % (label, timeout), head)
            return
        except urllib.error.URLError as e:
            msg = "连不上上游 %s %s（%s）。" % (label, upstream, getattr(e, "reason", e))
            if hint:
                msg += hint
            elif label == "Ryu":
                msg += "Ryu 起来了吗？ofctl_rest 加载了吗？"
            self.fail(502, msg, head)
            return
        except OSError as e:
            msg = "访问上游 %s %s 失败：%s" % (label, upstream, e)
            if hint:
                msg += "。" + hint
            self.fail(502, msg, head)
            return

        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")  # 轮询要实时值
        self.end_headers()
        if not head:
            self.send_body(payload)

    def fail(self, code, msg, head=False):
        body = json.dumps({"error": msg}, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not head:
            self.send_body(body)

    def send_body(self, body):
        # 页面刷新时浏览器会直接掐断连接，这不是错误，别让它刷屏
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


class ProxyHTTPServer(ThreadingHTTPServer):
    # http.server 的监听队列默认只有 5。页面一轮轮询会并发拉 16 台交换机的
    # 流表，超出的连接会被内核直接丢掉，浏览器要等 1 秒才重传；实测一轮
    # 从 ~60ms 变成 ~1030ms，正好是「流量显示慢一拍」的来源。
    request_queue_size = 128


def main():
    global UPSTREAM  # 必须在任何对 UPSTREAM 的引用之前声明
    port = int(sys.argv[1]) if len(sys.argv) > 1 else PORT
    if len(sys.argv) > 2:
        UPSTREAM = sys.argv[2].rstrip("/")

    try:
        srv = ProxyHTTPServer(("", port), Handler)
    except OSError as e:
        sys.exit("端口 %d 起不来：%s\n（换个端口：python3 serve.py 8001）" % (port, e))

    srv.daemon_threads = True
    print("页面目录 : %s" % ROOT)
    print("Ryu 上游 : %s" % UPSTREAM)
    print("Mininet  : %s" % AGENT)
    print("打开     : http://localhost:%d/mininet-topo-v2.html" % port)
    print("页面上 API 地址填 http://localhost:%d" % port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
