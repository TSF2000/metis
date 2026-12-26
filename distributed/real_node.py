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
        self.page("""仅连接可信主机。每次运行一个任务，1 线程，64 MiB Hash。
        <form method=post><p>主机 IPv4 <input required name=ip></p>
        <p>配对码 <input type=password required name=code maxlength=16></p>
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
            if not ip.is_private or ip.is_loopback or len(token)!=16 or not token.isalnum():
                raise ValueError()
            call = client(f"http://{ip}:8765",token)
            call("status")
        except (KeyError,TypeError,ValueError,OSError):
            return self.page("配对失败，请返回检查地址、配对码和网络。")
        self.page("已配对。可关闭网页，请保留启动窗口，完成后自动退出。")
        self.server.call = call


def main():
    role = "mac" if sys.platform=="darwin" else "laptop"
    if not PATHS[role].is_file():
        raise FileNotFoundError(PATHS[role])
    with ThreadingHTTPServer(("127.0.0.1",0),Pair) as server:
        server.role = role
        server.host = f"127.0.0.1:{server.server_port}"
        server.route = "/"+secrets.token_hex(16)
        server.call = None
        url = "http://"+server.host+server.route
        print(url,flush=True)
        webbrowser.open(url)
        server.timeout = .25
        while not server.call:
            server.handle_request()
    stop = threading.Event()
    timer = threading.Timer(3600,stop.set)
    timer.daemon = True
    timer.start()
    work(server.call,role,stop,lambda c:run(role,c))


if __name__=="__main__":
    main()
