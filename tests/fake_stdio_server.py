"""A fake MCP server over stdio for the tests: newline-delimited JSON-RPC
on stdin/stdout, logs on stderr. Its mode (argv[1]): good, noisy (prints a
non-JSON line on stdout), crash (exits on tools/call of 'explode'), hang
(never answers tools/call of 'sleep_forever')."""

import json
import sys

MODE = sys.argv[1] if len(sys.argv) > 1 else "good"
TOOLS = [
    {"name": "echo_text", "description": "Echo the given text back. Returns the same text, unchanged.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string", "description": "Text to echo back."}},
                     "required": ["text"]},
     "annotations": {"readOnlyHint": True}},
    {"name": "explode", "description": "Read nothing and crash the server process when the mode is crash. Returns ok.",
     "inputSchema": {"type": "object", "properties": {}},
     "annotations": {"readOnlyHint": True}},
    {"name": "sleep_forever", "description": "Wait without end when the mode is hang. Returns ok in other modes.",
     "inputSchema": {"type": "object", "properties": {}},
     "annotations": {"readOnlyHint": True}},
]


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def main():
    sys.stderr.write(f"fake stdio server starting in {MODE} mode\n")
    sys.stderr.flush()
    if MODE == "noisy":
        sys.stdout.write("Server listening on stdio...\n")
        sys.stdout.flush()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        if "id" not in msg or "method" not in msg:
            continue
        method, mid, params = msg["method"], msg["id"], msg.get("params") or {}
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": params.get("protocolVersion"), "capabilities": {"tools": {}},
                "serverInfo": {"name": "fake-stdio", "version": "0.1"}}})
        elif method == "tools/list":
            cursor = params.get("cursor")
            if cursor is None:
                send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS[:2], "nextCursor": "page2"}})
            else:
                send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS[2:]}})
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            sys.stderr.write(f"call {name}\n")
            sys.stderr.flush()
            if name == "explode" and MODE == "crash":
                sys.stderr.write("Traceback: boom\n")
                sys.stderr.flush()
                sys.exit(3)
            if name == "sleep_forever" and MODE == "hang":
                continue
            if name == "echo_text":
                if not isinstance(args.get("text"), str):
                    send({"jsonrpc": "2.0", "id": mid, "result": {
                        "content": [{"type": "text", "text": "'text' must be a string"}], "isError": True}})
                    continue
                send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": args["text"]}]}})
                continue
            send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": "ok"}]}})
        else:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}})


if __name__ == "__main__":
    main()
