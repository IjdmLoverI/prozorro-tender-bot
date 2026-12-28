"""Serve the demo page over HTTP, with /healthz. Safe to expose: it stores and reads nothing.

The page is built once at start-up from the recorded tenders. There is no input, no database
that outlives the run, no outgoing request and no secret, so strangers cannot run up a bill
or leave data behind.
"""

from __future__ import annotations

import http.server
import logging
import urllib.request

log = logging.getLogger(__name__)


def make_handler(page: bytes) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "tenderbot-demo"

        def _send(self, status: int, body: bytes, kind: str, head_only: bool = False) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'"
            )
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def _route(self, head_only: bool) -> None:
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                self._send(200, page, "text/html; charset=utf-8", head_only)
            elif path == "/healthz":
                self._send(200, b"ok\n", "text/plain; charset=utf-8", head_only)
            else:
                self._send(404, b"not found\n", "text/plain; charset=utf-8", head_only)

        def do_GET(self) -> None:
            self._route(head_only=False)

        def do_HEAD(self) -> None:
            self._route(head_only=True)

        def log_message(self, format: str, *args: object) -> None:
            log.info("%s %s", self.address_string(), format % args)

    return Handler


def make_server(page: str, host: str, port: int) -> http.server.ThreadingHTTPServer:
    return http.server.ThreadingHTTPServer((host, port), make_handler(page.encode("utf-8")))


def serve(page: str, host: str = "0.0.0.0", port: int = 8080) -> None:
    server = make_server(page, host, port)
    log.info("demo page on http://%s:%d/ (health: /healthz)", host, port)
    try:
        server.serve_forever()
    finally:
        server.server_close()


def healthcheck(url: str, timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status == 200
    except OSError:
        return False
