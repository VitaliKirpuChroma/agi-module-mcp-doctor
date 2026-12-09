"""HTTP: the request and response a module's routes work with, and the
transport that moves their bytes: a threading server on 127.0.0.1 that
can stream events and notices when the caller has gone away."""

import json
import mimetypes
import select
import socket
import socketserver
import threading
import time
import traceback
import urllib.parse
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional

TYPES = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".ico": "image/x-icon", ".woff2": "font/woff2", ".pdf": "application/pdf",
    ".txt": "text/plain; charset=utf-8", ".md": "text/plain; charset=utf-8", ".csv": "text/csv; charset=utf-8",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".zip": "application/zip",
}


def content_type(name: str) -> str:
    ext = Path(name).suffix.lower()
    return TYPES.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"


def _never() -> bool:
    return False


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class Request:
    method: str
    path: str
    query: Dict[str, str] = field(default_factory=dict)
    headers: Dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    params: Dict[str, str] = field(default_factory=dict)
    cancelled: Callable[[], bool] = _never

    def header(self, name: str, default: str = "") -> str:
        return self.headers.get(name.lower(), default)

    def arg(self, name: str, default: str = "") -> str:
        return self.query.get(name, default)

    def int_arg(self, name: str, default: int, low: Optional[int] = None, high: Optional[int] = None) -> int:
        try:
            value = int(self.query.get(name, ""))
        except ValueError:
            value = default
        if low is not None:
            value = max(low, value)
        if high is not None:
            value = min(high, value)
        return value

    def json(self) -> Any:
        try:
            return json.loads(self.body.decode("utf-8") or "null")
        except (ValueError, UnicodeDecodeError):
            raise HttpError(400, "the body is not JSON") from None


@dataclass
class Response:
    status: int = 200
    body: bytes = b""
    content_type: str = ""
    headers: Dict[str, str] = field(default_factory=dict)
    stream: Optional[Callable[["EventWriter"], None]] = None

    @classmethod
    def json(cls, value: Any, status: int = 200) -> "Response":
        return cls(status, json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"), "application/json")

    @classmethod
    def html(cls, text: str, status: int = 200) -> "Response":
        return cls(status, text.encode("utf-8"), "text/html; charset=utf-8")

    @classmethod
    def text(cls, text: str, status: int = 200) -> "Response":
        return cls(status, text.encode("utf-8"), "text/plain; charset=utf-8")

    @classmethod
    def data(cls, body: bytes, kind: str, filename: str = "") -> "Response":
        headers = {}
        if filename:
            quoted = urllib.parse.quote(filename)
            headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quoted}"
        return cls(200, body, kind, headers)

    @classmethod
    def file(cls, path: Path, download: bool = False) -> "Response":
        path = Path(path)
        return cls.data(path.read_bytes(), content_type(path.name), path.name if download else "")

    @classmethod
    def redirect(cls, location: str, headers: Optional[Dict[str, str]] = None) -> "Response":
        return cls(303, headers={"Location": location, **(headers or {})})

    @classmethod
    def error(cls, status: int, message: str) -> "Response":
        return cls.json({"error": message}, status)


class EventWriter:
    def __init__(self, wfile):
        self._wfile = wfile
        self._lock = threading.Lock()
        self.closed = False

    def send(self, message: Any) -> bool:
        data = json.dumps(message, ensure_ascii=False, default=str)
        return self._write(f"event: message\ndata: {data}\n\n")

    def _write(self, text: str) -> bool:
        with self._lock:
            if self.closed:
                return False
            try:
                self._wfile.write(text.encode("utf-8"))
                self._wfile.flush()
                return True
            except (OSError, ValueError):
                self.closed = True
                return False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "agi-module"
    sys_version = ""
    timeout = 120
    app: Any = None
    max_body = 64 << 20

    def do_GET(self):
        self._serve()

    def do_POST(self):
        self._serve()

    def do_PUT(self):
        self._serve()

    def do_PATCH(self):
        self._serve()

    def do_DELETE(self):
        self._serve()

    def _serve(self) -> None:
        self._gone_at, self._gone_was = 0.0, False
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > self.max_body:
            self.close_connection = True
            self._send(Response.error(413, f"too large: the limit is {self.max_body >> 20} MB"))
            return
        body = self.rfile.read(length) if length > 0 else b""
        parts = urllib.parse.urlsplit(self.path)
        query = {k: v[-1] for k, v in urllib.parse.parse_qs(parts.query, keep_blank_values=True).items()}
        request = Request(self.command, urllib.parse.unquote(parts.path), query,
                          {k.lower(): v for k, v in self.headers.items()}, body, cancelled=self._gone)
        try:
            response = self.app.handle(request)
        except Exception:
            traceback.print_exc()
            response = Response.error(500, "the module failed on this request: see its log")
        if response.stream is not None:
            self._stream(response)
        else:
            self._send(response)

    def _gone(self) -> bool:
        now = time.monotonic()
        if self._gone_was or now - self._gone_at < 0.25:
            return self._gone_was
        self._gone_at = now
        try:
            readable, _, _ = select.select([self.connection], [], [], 0)
            self._gone_was = bool(readable) and self.connection.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError):
            self._gone_was = True
        return self._gone_was

    def _send(self, r: Response) -> None:
        try:
            self.send_response(r.status)
            if r.content_type:
                self.send_header("Content-Type", r.content_type)
            for name, value in r.headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(r.body)))
            self.end_headers()
            self.wfile.write(r.body)
        except OSError:
            self.close_connection = True

    def _stream(self, r: Response) -> None:
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.flush()
        except OSError:
            self.close_connection = True
            return
        try:
            r.stream(EventWriter(self.wfile))
        except Exception:
            traceback.print_exc()

    def log_request(self, code="-", size="-"):
        path = self.path.split("?")[0]
        if path != "/health":
            print(f"{self.command} {path} {getattr(code, 'value', code)}", flush=True)

    def log_error(self, fmt, *args):
        print("http: " + (fmt % args), flush=True)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 64

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def make_server(app: Any, host: str = "127.0.0.1", port: Optional[int] = None) -> Server:
    handler = type("BoundHandler", (Handler,), {"app": app, "max_body": app.max_body})
    return Server((host, app.cfg.port if port is None else port), handler)
