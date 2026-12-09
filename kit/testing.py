"""For a module's tests: a config in a temp folder, requests answered
without a socket, a live server on a free port, and the checks every
module's tools must pass before the agent meets them."""

import json
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from .config import Config, read_manifest
from .web import Request, Response, make_server

KEY = "test-key"


def config(tmp: Path, module_dir: Optional[Path] = None, **settings: str) -> Config:
    tmp = Path(tmp)
    manifest = read_manifest(module_dir) if module_dir else {}
    merged = {str(s.get("key")): str(s.get("default") or "") for s in manifest.get("settings") or []}
    merged.update(settings)
    ui = str(manifest.get("ui") or "/ui/").strip("/")
    return Config(
        module_id=str(manifest.get("id") or "test-module"), name=str(manifest.get("name") or "Test module"),
        version=str(manifest.get("version") or "1.2.3"), port=0, key=KEY,
        data_dir=tmp / "data", module_dir=Path(module_dir) if module_dir else tmp,
        work_dir=tmp / "work", ui_path="/" + ui + "/", settings=merged)


class HttpFailure(AssertionError):
    def __init__(self, status: int, message: Any):
        super().__init__(f"{status}: {message}")
        self.status = status
        self.message = message


class Client:
    def __init__(self, app: Any):
        self.app = app
        self._id = 0

    def request(self, method: str, path: str, *, body: bytes = b"", json_body: Any = None,
                query: Optional[Dict[str, str]] = None, key: Optional[str] = KEY,
                headers: Optional[Dict[str, str]] = None) -> Response:
        head = {k.lower(): v for k, v in (headers or {}).items()}
        if key:
            head["authorization"] = "Bearer " + key
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            head["content-type"] = "application/json"
        return self.app.handle(Request(method, path, dict(query or {}), head, body))

    def get(self, route: str, **query: str) -> Any:
        return self._value(self.request("GET", self.app.cfg.ui_path + route, query=query))

    def post(self, route: str, json_body: Any = None, *, body: bytes = b"", **query: str) -> Any:
        return self._value(self.request("POST", self.app.cfg.ui_path + route, json_body=json_body,
                                        body=body, query=query))

    def delete(self, route: str, **query: str) -> Any:
        return self._value(self.request("DELETE", self.app.cfg.ui_path + route, query=query))

    @staticmethod
    def _value(response: Response) -> Any:
        if "json" in response.content_type:
            value = json.loads(response.body.decode("utf-8"))
            if response.status >= 400:
                raise HttpFailure(response.status, value.get("error") if isinstance(value, dict) else value)
            return value
        if response.status >= 400:
            raise HttpFailure(response.status, response.body[:200])
        return response.body

    def rpc(self, method: str, params: Optional[dict] = None) -> dict:
        self._id += 1
        response = self.request("POST", "/mcp", json_body={"jsonrpc": "2.0", "id": self._id,
                                                           "method": method, "params": params or {}})
        answer = json.loads(response.body.decode("utf-8"))
        if "error" in answer:
            raise AssertionError(answer["error"]["message"])
        return answer["result"]

    def call(self, tool: str, args: Optional[dict] = None) -> dict:
        return self.rpc("tools/call", {"name": tool, "arguments": args or {}})

    def text(self, tool: str, args: Optional[dict] = None) -> str:
        result = self.call(tool, args)
        text = "\n".join(c["text"] for c in result["content"] if c["type"] == "text")
        if result.get("isError"):
            raise AssertionError(f"{tool} failed: {text}")
        return text

    def error(self, tool: str, args: Optional[dict] = None) -> str:
        result = self.call(tool, args)
        if not result.get("isError"):
            raise AssertionError(f"{tool} did not fail")
        return "\n".join(c["text"] for c in result["content"] if c["type"] == "text")


@contextmanager
def live(app: Any) -> Iterator[str]:
    server = make_server(app, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def tool_problems(app: Any, budget: int = 14000) -> List[str]:
    found: List[str] = []
    module_id = app.cfg.module_id
    for tool in app.tools:
        found.extend(tool.problems())
        if len(module_id) + 2 + len(tool.name) > 54:
            found.append(f"tool {tool.name}: {module_id}__{tool.name} is longer than 54 characters")
        if tool.description.strip().lower().startswith(("this tool", "tool that", "a tool")):
            found.append(f"tool {tool.name}: start its description with what it does, not 'this tool'")
    size = len(json.dumps(app.tools.definitions(), ensure_ascii=False))
    if size > budget:
        found.append(f"the tool list is {size} characters (about {size // 4} tokens); keep it under {budget}")
    manifest = read_manifest(app.cfg.module_dir)
    if manifest and len(str(manifest.get("description") or "")) < 40:
        found.append("module.json: its description is what people and the agent read first: say what it is for")
    return found
