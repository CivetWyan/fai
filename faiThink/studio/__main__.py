"""Loopback control room and a distinct read-only OBS origin."""
import argparse
import hmac
import json
import logging
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from faiThink.studio.camera import HERE, HOME
from faiThink.studio.session import Studio, setup


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, app, port, control=False):
        self.app = app
        self.control = control
        self.token = secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", port), Handler)
        self.host = f"127.0.0.1:{self.server_port}"


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        pass

    def valid(self):
        return (self.headers.get("Host") == self.server.host and
                self.headers.get("Sec-Fetch-Site", "") in ("", "none", "same-origin", "same-site"))

    def headers_for(self, kind, code=200, length=None):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; object-src 'none'; frame-ancestors 'none'; "
                         "form-action 'none'; base-uri 'none'; style-src 'self' 'unsafe-inline'")
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def reply(self, value, code=200):
        buf = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        self.headers_for("application/json; charset=utf-8", code, len(buf))
        self.wfile.write(buf)

    def do_GET(self):
        if not self.valid():
            return self.reply({}, 403)
        path = urlsplit(self.path).path
        app = self.server.app
        if path == "/favicon.ico":
            return self.headers_for("image/x-icon", 204, 0)
        if path == "/api/state":
            state = app.status()
            if self.server.control:
                state = dict(state, bili=app.bili.status())
            return self.reply(state)
        if path == "/api/health":
            return self.reply(dict(app="faiThink.studio", control=self.server.control))
        if path == "/api/setup" and self.server.control:
            return self.reply(dict(**setup(), token=self.server.token, out=self.server.server_port+1,
                                   poster=(HOME/"cover.jpg").is_file()))
        if path == "/cover.jpg" and self.server.control and (HOME/"cover.jpg").is_file():
            buf = (HOME/"cover.jpg").read_bytes()
            self.headers_for("image/jpeg", length=len(buf))
            return self.wfile.write(buf)
        if path == "/game.mjpg":
            return self.stream()
        files = {"/studio.css": ("studio.css","text/css"), "/studio.js": ("studio.js","text/javascript"),
                 "/": ("index.html" if self.server.control else "live.html","text/html")}
        if not self.server.control:
            files.update({k: ("live.html","text/html") for k in ("/overlay","/clean")})
        if path not in files:
            return self.reply({},404)
        filename, kind = files[path]
        buf = (HERE / filename).read_bytes()
        self.headers_for(kind + "; charset=utf-8", length=len(buf))
        self.wfile.write(buf)

    def stream(self):
        self.connection.settimeout(5)
        self.headers_for("multipart/x-mixed-replace; boundary=thinkframe")
        index = -1
        try:
            while not self.server.app.finished.is_set():
                seq, frame = self.server.app.video.next(index)
                if not frame or index == seq:
                    if self.server.app.phase not in ("playing", "paused"):
                        break
                    continue
                index = seq
                self.wfile.write(b"--thinkframe\r\nContent-Type: image/jpeg\r\nContent-Length: " +
                                 str(len(frame)).encode() + b"\r\n\r\n")
                self.wfile.write(frame)
                self.wfile.write(b"\r\n")
        except OSError:
            pass

    def do_POST(self):
        # Consume a bounded body before replying. Closing with unread bytes can
        # reset the TCP connection on Windows and discard a legitimate 403.
        try:
            size = int(self.headers.get("Content-Length", "-1"))
            if not 0 < size <= 4096 or "Transfer-Encoding" in self.headers:
                raise ValueError
            raw = self.rfile.read(size)
        except (OSError, ValueError):
            return self.reply({"error":"无效请求"},400)
        if (not self.server.control or not self.valid() or
                self.headers.get("Origin") != "http://"+self.server.host or
                not hmac.compare_digest(self.headers.get("X-Studio", "").encode(), self.server.token.encode()) or
                self.headers.get_content_type() != "application/json"):
            return self.reply({},403)
        try:
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self.reply({"error":"无效请求"},400)
        try:
            app = self.server.app
            if self.path == "/api/start":
                app.start(body)
            elif self.path == "/api/clear":
                return self.reply(app.clear(body))
            elif self.path == "/api/bili":
                if body.get("close") is True:
                    app.bili.close()
                else:
                    app.bili.open(body.get("hud", app.bili.hud))
                return self.reply(app.bili.status())
            elif self.path == "/api/probe":
                return self.reply(app.probe(body))
            elif self.path in ("/api/pause", "/api/resume", "/api/stop", "/api/camera"):
                app.command(self.path.split("/")[-1])
            elif self.path == "/api/exit":
                with app.lock:
                    app.require_idle()
                self.reply({"ok":True})
                self.server.shutdown()
                return
            else:
                return self.reply({},404)
            self.reply({"ok":True})
        except ValueError as exc:
            self.reply({"error":str(exc)},400)
        except (TypeError, OSError):
            self.reply({"error":"请检查配置和本地运行环境"},400)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--bili", action="store_true", help="打开直播姬专用的原版画面窗口")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65534:
        parser.error("端口范围 1024–65534")
    url = f"http://127.0.0.1:{args.port}/"
    try:
        with urlopen(url+"api/health", timeout=1) as reply:
            existing = json.loads(reply.read(512)) == {"app":"faiThink.studio", "control":True}
    except (OSError, ValueError):
        existing = False
    if existing:
        print("直播台已在运行", url)
        if args.bili:
            try:
                with urlopen(url+"api/setup",timeout=2) as r:
                    token=json.load(r)["token"]
                req=Request(url+"api/bili",data=b"{}",headers={
                    "Content-Type":"application/json","Origin":url.rstrip("/"),"X-Studio":token})
                with urlopen(req,timeout=35) as r:
                    print("直播姬窗口",json.load(r)["title"])
            except (OSError,ValueError,KeyError):
                raise SystemExit("请检查直播台版本。旧版需要先在页面底部关闭直播台，再重新启动。")
        if args.open:
            webbrowser.open(url)
        return
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    studio = Studio()
    with Server(studio, args.port, True) as controller, Server(studio, args.port+1) as audience:
        threading.Thread(target=audience.serve_forever, daemon=True).start()
        print("faiThink 控制台", url, "\n观众画面", f"http://127.0.0.1:{args.port+1}/",
              "\n请保持此窗口开启。停止直播后按 Ctrl+C 退出。", flush=True)
        if args.bili:
            studio.bili.open()
            print("请在直播姬添加窗口采集，选择 faiThink Live / faiThinkLive.exe",flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            controller.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            studio.bili.close()
            if not studio.finished.is_set():
                studio.command("stop")
                studio.finished.wait()
            audience.shutdown()


if __name__ == "__main__":
    main()
