"""The MCP client: what a server is (ServerSpec: a URL with headers, or a
command), and the session over a transport: initialize, the initialized
notification, paged tools/prompts/resources lists and tools/call."""

import itertools
import re
import shlex
import sys
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .transport import (HttpTransport, McpTimeout, ProtocolError, StdioTransport, Transport,
                        TransportError)

PROTOCOL_VERSION = "2025-06-18"
SECRET_HEADER = re.compile(r"(authorization|cookie|key|token|secret|auth|session|password)", re.I)
MAX_PAGES = 50


class RpcError(Exception):
    def __init__(self, code: Any, message: str, data: Any = None):
        super().__init__(f"{message} (JSON-RPC error {code})")
        self.code = code
        self.message = message
        self.data = data


def split_command(text: str) -> List[str]:
    text = (text or "").strip()
    if not text:
        return []
    if sys.platform != "win32":
        return shlex.split(text)
    parts = shlex.split(text, posix=False)
    return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in "\"'" else p for p in parts]


def normal_url(url: str) -> str:
    url = (url or "").strip()
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"'{url}' is not an http(s) address like http://127.0.0.1:8000/mcp")
    if parts.path == "":
        url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, "/mcp", parts.query, ""))
    return url


@dataclass
class ServerSpec:
    name: str
    kind: str
    url: str = ""
    headers: Dict[str, str] = field(default_factory=dict)
    command: List[str] = field(default_factory=list)
    cwd: str = ""
    env: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind, "url": self.url, "headers": dict(self.headers),
                "command": list(self.command), "cwd": self.cwd, "env": dict(self.env)}

    @classmethod
    def from_dict(cls, d: dict) -> "ServerSpec":
        return cls(name=d.get("name", ""), kind=d.get("kind", ""), url=d.get("url", ""),
                   headers=dict(d.get("headers") or {}), command=list(d.get("command") or []),
                   cwd=d.get("cwd", ""), env=dict(d.get("env") or {}))

    def target(self) -> str:
        return self.url if self.kind == "http" else " ".join(self.command)

    def secret_headers(self) -> List[str]:
        return [k for k in self.headers if SECRET_HEADER.search(k)]

    def without_secrets(self) -> "ServerSpec":
        hidden = set(self.secret_headers())
        return ServerSpec(self.name, self.kind, self.url, {k: v for k, v in self.headers.items() if k not in hidden},
                          list(self.command), self.cwd, dict(self.env))

    def public(self) -> dict:
        out = self.to_dict()
        out["headers"] = {k: ("•••" if k in self.secret_headers() else v) for k, v in self.headers.items()}
        out["env"] = {k: "•••" for k in self.env}
        out["target"] = self.target()
        return out


class McpClient:
    def __init__(self, transport: Transport, timeout: float = 20.0):
        self.transport = transport
        self.timeout = timeout
        self._ids = itertools.count(1)
        self.server_info: dict = {}
        self.capabilities: dict = {}
        self.instructions = ""
        self.protocol_version = ""

    def __enter__(self) -> "McpClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def request(self, method: str, params: Optional[dict] = None, timeout: Optional[float] = None) -> dict:
        msg: Dict[str, Any] = {"jsonrpc": "2.0", "id": next(self._ids), "method": method}
        if params is not None:
            msg["params"] = params
        answer = self.transport.request(msg, timeout or self.timeout)
        if answer.get("jsonrpc") != "2.0":
            self.transport.note("its answers do not carry \"jsonrpc\": \"2.0\"")
        if "error" in answer:
            err = answer.get("error") if isinstance(answer.get("error"), dict) else {}
            raise RpcError(err.get("code"), str(err.get("message") or "error"), err.get("data"))
        result = answer.get("result")
        if not isinstance(result, dict):
            raise ProtocolError(f"its result for {method} is not an object")
        return result

    def notify(self, method: str, params: Optional[dict] = None) -> None:
        msg: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.transport.notify(msg, self.timeout)

    def initialize(self) -> dict:
        result = self.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "mcp-doctor", "title": "MCP Doctor", "version": "0.1.0"}})
        self.server_info = result.get("serverInfo") if isinstance(result.get("serverInfo"), dict) else {}
        self.capabilities = result.get("capabilities") if isinstance(result.get("capabilities"), dict) else {}
        self.instructions = str(result.get("instructions") or "")
        self.protocol_version = str(result.get("protocolVersion") or "")
        if not self.protocol_version:
            self.transport.note("its initialize result has no protocolVersion")
        if not result.get("serverInfo"):
            self.transport.note("its initialize result has no serverInfo")
        self.transport.protocol_version = self.protocol_version or PROTOCOL_VERSION
        self.notify("notifications/initialized")
        return result

    def list_all(self, method: str, key: str) -> List[dict]:
        items: List[dict] = []
        cursor = None
        seen = set()
        for _ in range(MAX_PAGES):
            result = self.request(method, {"cursor": cursor} if cursor else {})
            page = result.get(key)
            if not isinstance(page, list):
                raise ProtocolError(f"its {method} result has no '{key}' list")
            items.extend(x for x in page if isinstance(x, dict))
            cursor = result.get("nextCursor")
            if not cursor:
                return items
            if cursor in seen:
                self.transport.note(f"its {method} pages repeat the cursor {cursor!r}")
                return items
            seen.add(cursor)
        self.transport.note(f"its {method} gave more than {MAX_PAGES} pages; read the first {MAX_PAGES}")
        return items

    def list_tools(self) -> List[dict]:
        return self.list_all("tools/list", "tools")

    def list_prompts(self) -> List[dict]:
        return self.list_all("prompts/list", "prompts") if "prompts" in self.capabilities else []

    def list_resources(self) -> List[dict]:
        return self.list_all("resources/list", "resources") if "resources" in self.capabilities else []

    def call_tool(self, name: str, args: Optional[dict] = None, timeout: Optional[float] = None) -> dict:
        return self.request("tools/call", {"name": name, "arguments": args or {}}, timeout)

    def close(self) -> None:
        self.transport.close()


def make_transport(spec: ServerSpec) -> Transport:
    if spec.kind == "http":
        return HttpTransport(spec.url, spec.headers)
    if spec.kind == "stdio":
        return StdioTransport(spec.command, spec.cwd, spec.env)
    raise TransportError(f"unknown server kind '{spec.kind}'")


def open_client(spec: ServerSpec, timeout: float = 20.0) -> McpClient:
    client = McpClient(make_transport(spec), timeout)
    try:
        client.initialize()
    except BaseException:
        client.close()
        raise
    return client


Opener = Callable[[ServerSpec, float], McpClient]
FAILURES = (TransportError, McpTimeout, ProtocolError, RpcError)
