import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from src.crawler.config import Block, Limits, SiteConfig

ROBOTS = "User-agent: *\nDisallow: /private\n"

JS_PAGE = """<html><head><title>JS</title></head><body><div id="app"></div>
<script>document.getElementById("app").innerHTML = "<p>Rendered by script</p>";</script></body></html>"""


def page(title: str, body: str, links: list[str] | None = None) -> str:
    anchors = "".join(f'<a href="{href}">{href}</a> ' for href in links or [])
    return (
        f"<html><head><title>{title}</title></head><body><nav>{anchors}</nav>"
        f"<article><h1>{title}</h1><p>{body}</p></article></body></html>"
    )


class LocalSite:
    """Test site served from a thread: per-path hit counters drive pages that change between attempts."""

    def __init__(self) -> None:
        self.hits: Counter[str] = Counter()
        self.hit_times: list[tuple[str, float]] = []
        self.pages: dict[str, str] = {}
        self.raw: dict[str, tuple[str, bytes]] = {}
        self.robots_failures = 0
        self.redirects: dict[str, str] = {}
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                site.hits[self.path] += 1
                site.hit_times.append((self.path, time.time()))
                if self.path in site.redirects:
                    self.send_response(301)
                    self.send_header("Location", site.redirects[self.path])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status, content_type, body = site.respond(self.path, site.hits[self.path])
                encoded = body if isinstance(body, bytes) else body.encode()
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.host = f"127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def respond(self, path: str, hit: int) -> tuple[int, str, str | bytes]:
        html = "text/html; charset=utf-8"
        if path == "/robots.txt":
            return (500, "text/plain", "") if hit <= self.robots_failures else (200, "text/plain", ROBOTS)
        if path in self.pages:
            return 200, html, self.pages[path]
        if path in self.raw:
            return 200, *self.raw[path]
        if path == "/":
            links = ["/a", "/empty", "/error", "/flaky", "/gone", "/private", "/slow", "/external"]
            return 200, html, page("Home", "Welcome home", links + ["https://example.com/x"])
        if path == "/a":
            return 200, html, page("Page A", "Alpha text", ["/a/child", "/a#section"])
        if path == "/a/child":
            return 200, html, page("Child", "Child text")
        if path == "/empty":
            return 200, html, "<html><head><title>Empty</title></head><body></body></html>"
        if path == "/error":
            return 500, html, "boom"
        if path == "/flaky":
            return (500, html, "boom") if hit == 1 else (200, html, page("Flaky", "Recovered text"))
        if path == "/slow":
            time.sleep(0.3)
            return 200, html, page("Slow", "Slow text")
        if path == "/too-slow":
            time.sleep(2)
            return 200, html, page("Too slow", "Never seen")
        if path == "/blocked":
            if hit == 1:
                return 200, html, page("Captcha", "Доступ ограничен")
            return 200, html, page("Unblocked", "Real text", ["/after-block"])
        if path == "/after-block":
            return 200, html, page("After", "After text")
        if path == "/ip":
            return 403, html, page("Forbidden", "Ваш IP заблокирован")
        if path == "/js":
            return 200, html, JS_PAGE
        if path == "/js-busy":
            return 200, html, JS_PAGE.replace("</script>", "setInterval(() => fetch('/hang'), 200);</script>")
        if path == "/hang":
            time.sleep(3)
            return 200, "text/plain", "late"
        if path.startswith("/slow/"):
            time.sleep(0.15)
            number = int(path.rsplit("/", 1)[1])
            return 200, html, page(f"Slow {number}", f"Text {number}")
        if path == "/slow-index":
            return 200, html, page("Index", "Many slow pages", [f"/slow/{n}" for n in range(12)])
        return 404, html, page("Not found", "Nothing here")

    def __enter__(self) -> LocalSite:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()


FAST = Limits(delay=0.0, timeout=1.0, max_attempts=3, backoff=0.02, cooldown=0.2, progress_every=0.05)


def make_config(site: LocalSite, tmp_path: Path, start: str = "/", **overrides: Any) -> SiteConfig:
    values = {
        "name": "local",
        "start_urls": [site.url + start],
        "data_dir": tmp_path,
        "limits": FAST,
        "browser": "never",
        "block": Block(phrases=["Доступ ограничен"], ip_phrases=["IP заблокирован"]),
    }
    return SiteConfig(**(values | overrides))
