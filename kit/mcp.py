"""MCP over JSON-RPC 2.0: initialize, ping, tools/list and tools/call,
answered from a ToolRegistry. A tool's failure is a result with isError,
so the agent reads it and tries again; only a broken request is a
JSON-RPC error."""

import base64
from typing import Any, List, Optional, Union

from .tools import Context, Result, ToolRegistry

PROTOCOL_VERSION = "2025-06-18"
PARSE_ERROR = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "not JSON"}}


def rpc_error(mid: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def render(result: Result, structured: bool = False) -> dict:
    text = result.text or ""
    if result.files:
        text = (text + "\n\n" if text else "") + "\n".join("File: " + str(f) for f in result.files)
    content: List[dict] = [{"type": "text", "text": text}]
    for data, mime in result.images:
        content.append({"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": mime})
    out: dict = {"content": content}
    if result.is_error:
        out["isError"] = True
    elif structured and result.data is not None:
        out["structuredContent"] = result.data
    return out


def progress_token(payload: Any) -> Any:
    if not isinstance(payload, dict) or payload.get("method") != "tools/call":
        return None
    params = payload.get("params")
    meta = params.get("_meta") if isinstance(params, dict) else None
    token = meta.get("progressToken") if isinstance(meta, dict) else None
    return token if isinstance(token, (str, int)) and not isinstance(token, bool) else None


class McpServer:
    def __init__(self, tools: ToolRegistry, name: str, version: str, title: str = "", instructions: str = ""):
        self._tools = tools
        self._info = {"name": name, "version": version}
        if title:
            self._info["title"] = title
        self._instructions = instructions.strip()

    def answer(self, payload: Any, ctx: Optional[Context] = None) -> Union[dict, list, None]:
        if isinstance(payload, list):
            if not payload:
                return rpc_error(None, -32600, "an empty batch")
            answers = [a for a in (self.handle(m, ctx) for m in payload) if a is not None]
            return answers or None
        return self.handle(payload, ctx)

    def handle(self, msg: Any, ctx: Optional[Context] = None) -> Optional[dict]:
        if not isinstance(msg, dict):
            return rpc_error(None, -32600, "not a JSON-RPC message")
        method, mid = msg.get("method"), msg.get("id")
        if mid is None:
            return None
        if not isinstance(method, str):
            return rpc_error(mid, -32600, "a request names its method")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        if method == "initialize":
            result: dict = {
                "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": self._info,
            }
            if self._instructions:
                result["instructions"] = self._instructions
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": self._tools.definitions()}
        elif method == "tools/call":
            tool = self._tools.find(params.get("name"))
            if tool is None:
                return rpc_error(mid, -32602, f"Unknown tool: {params.get('name')}. "
                                              f"The tools are: {', '.join(self._tools.names())}.")
            result = render(self._tools.call(tool.name, params.get("arguments"), ctx),
                            structured=tool.output_schema is not None or tool.structured)
        else:
            return rpc_error(mid, -32601, f"Method not found: {method}")
        return {"jsonrpc": "2.0", "id": mid, "result": result}
