"""Double-click launcher. Browser only submits pairing details to loopback."""
import ipaddress
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
from cluster import client, work
from real import run, PATHS
import sys


class Pair(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def page(self,text):
        body = ('<!doctype html><meta charset=utf-8><title>Metis</title>'
                '<main style="max-width:32em;margin:10vh auto;font:18px system-ui">'
                '<h2>Stockfish 19 · '+self.server.role+'</h2>'+text+'</main>').encode()
        self.send_response(200)
        self.send_header("Content-Type","text/html; charset=utf-8")
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Frame-Options","DENY")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != self.server.route or self.headers.get("Host")!=self.server.host:
            return self.send_error(404)
        info = ("每台最多并行 4 对，每引擎最多 12 线程、1024 MiB Hash。保留终端待命，Ctrl+C 退出。"
                if getattr(self.server, "arena", False) else "每次运行一个任务，1 线程，64 MiB Hash。")
        self.page("仅连接可信主机。"+info+"""
        <form method=post><p>主机 IPv4 <input required name=ip></p>
        <p>配对码 <input type=password required name=code maxlength=32></p>
        <button>加入实测</button></form>""")

    def do_POST(self):
        if (self.path!=self.server.route or self.headers.get("Host")!=self.server.host
                or self.headers.get("Origin")!="http://"+self.server.host):
            return self.send_error(403)
        try:
            n = int(self.headers["Content-Length"])
            if not 0<n<256:
                raise ValueError()
            form = parse_qs(self.rfile.read(n).decode())
            ip = ipaddress.IPv4Address(form["ip"][0].strip())
            token = form["code"][0].strip()
            if (not any(ip in ipaddress.ip_network(net) for net in
                        ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
                    or len(token) != 16 or not token.isascii() or not token.isalnum()):
                raise ValueError()
            if getattr(self.server, "arena", False):
                from arena_worker import Connection
                call = Connection(str(ip), token.lower())
                try:
                    version = call("status").get("protocol")
                except ValueError as error:
                    call.close()
                    if "HTTP 403" in str(error):
                        return self.page("配对失败，主机拒绝了配对码。请核对主机地址、固定码及是否重复启动。")
                    return self.page("配对失败，响应异常。请确认主机运行的是新版实战程序。")
                if version != 3:
                    call.close()
                    return self.page("配对失败，协议版本不匹配。请使用同版实战主机和 ArenaNode.zip。")
            else:
                call = client(f"http://{ip}:8765",token)
                call("status")
        except OSError:
            return self.page("配对失败，无法连接主机。请检查 IPv4、同一 /24 网段、TCP 8765 及防火墙。")
        except (KeyError,TypeError,ValueError):
            return self.page("配对失败，请检查局域网 IPv4 和 16 位配对码格式。")
        if getattr(self.server, "arena", False):
            self.page("已配对。请保留终端，轮次结束后保持待命，Ctrl+C 退出。")
        else:
            self.page("已配对。可关闭网页，请保留启动窗口，完成后自动退出。")
        self.server.call = call


def main(runner=run, timeout=3600, arena=False):
    role = "mac" if sys.platform=="darwin" else "laptop"
    if not PATHS[role].is_file():
        raise FileNotFoundError(PATHS[role])
    with ThreadingHTTPServer(("127.0.0.1",0),Pair) as server:
        server.role = role
        server.arena = arena
        server.host = f"127.0.0.1:{server.server_port}"
        server.route = "/"+secrets.token_hex(16)
        server.call = None
        url = "http://"+server.host+server.route
        print(url,flush=True)
        webbrowser.open(url)
        server.timeout = .25
        while not server.call:
            server.handle_request()
    if arena:
        from arena_worker import dispatch
        return dispatch(server.call, role, threading.Event(), runner)
    stop = threading.Event()
    if timeout:
        timer = threading.Timer(timeout, stop.set)
        timer.daemon = True
        timer.start()
    work(server.call,role,stop,lambda c:runner(role,c))


if __name__=="__main__":
    main()
