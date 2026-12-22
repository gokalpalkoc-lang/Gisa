"""Footage download: a Wi-Fi hotspot plus a small read-only HTTP server."""
import hmac
import json
import re
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from .wire import derive

HOTSPOT_ADDRESS = "10.42.0.1"  # NetworkManager's default for shared connections


class FootageServer:
    def __init__(self, root: Path, key: bytes, name: str, host: str = "0.0.0.0", port: int = 8080, hotspot: bool = True):
        self.root, self.name, self.host, self.port, self.hotspot = root.resolve(), name, host, port, hotspot
        self._password, self._token = derive(key, "wifi"), derive(key, "http")
        self._server: ThreadingHTTPServer | None = None

    def start(self) -> dict:
        """Turn everything on (safe to repeat) and say how to connect."""
        if self._server is None:
            if self.hotspot:
                subprocess.run(
                    ["nmcli", "device", "wifi", "hotspot", "con-name", "gisa-footage", "ssid", self.name,
                     "password", self._password],
                    check=True, capture_output=True, timeout=30,
                )  # fmt: skip
            self._server = ThreadingHTTPServer((self.host, self.port), self._handler())
            self._server.daemon_threads = True
            threading.Thread(target=self._server.serve_forever, daemon=True).start()
        port = self._server.server_address[1]
        return {
            "ssid": self.name if self.hotspot else None,
            # Without a hotspot the app uses the address it already connected to.
            "url": f"http://{HOTSPOT_ADDRESS}:{port}" if self.hotspot else None,
            "port": port,
        }

    def stop(self) -> None:
        if self._server is None:
            return
        self._server.shutdown()
        self._server.server_close()
        self._server = None
        if self.hotspot:
            subprocess.run(["nmcli", "connection", "down", "gisa-footage"], capture_output=True, timeout=30)

    def files(self) -> list[dict]:
        return [
            {"path": quote(p.relative_to(self.root).as_posix()), "size": p.stat().st_size}
            for p in sorted(self.root.rglob("*"))
            if p.is_file() and not p.is_symlink()
        ]

    def _handler(outer):
        class Handler(BaseHTTPRequestHandler):
            timeout = 30

            def log_message(self, *args):
                pass

            def do_GET(self):
                given = self.headers.get("Authorization", "")
                if not hmac.compare_digest(given.encode(), f"Bearer {outer._token}".encode()):
                    return self.send_error(401)
                path = unquote(urlsplit(self.path).path)
                if path == "/files":
                    data = json.dumps(outer.files()).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                elif path.startswith("/files/"):
                    self._file(path.removeprefix("/files/"))
                else:
                    self.send_error(404)

            def _file(self, name: str):
                try:
                    target = (outer.root / name).resolve()
                    ok = target.is_relative_to(outer.root) and target.is_file()
                except (OSError, ValueError):
                    ok = False
                if not ok:
                    return self.send_error(404)
                size, start = target.stat().st_size, 0
                wanted = re.fullmatch(r"bytes=(\d{1,15})-", self.headers.get("Range", ""))
                if wanted:
                    start = int(wanted[1])
                    if start >= size:
                        return self.send_error(416)
                self.send_response(206 if wanted else 200)
                if wanted:
                    self.send_header("Content-Range", f"bytes {start}-{size - 1}/{size}")
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(size - start))
                self.end_headers()
                left = size - start
                with target.open("rb") as fh:
                    fh.seek(start)
                    while left and (block := fh.read(min(65536, left))):
                        self.wfile.write(block)
                        left -= len(block)

        return Handler
