"""Live checks against a running server: one tool call sorted into what
happened (ok, a tool error, a rejected call, a protocol error, a timeout,
a crash), the bad-input probes on read-only tools, the call without the
key, and the fuzz run."""

import json
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from kit import Context

from . import fuzz
from .client import McpClient, RpcError, ServerSpec
from .lint import is_read_only
from .rules import Finding
from .transport import McpTimeout, ProtocolError, TransportError

BAD = ("crash", "timeout", "protocol_error")


@dataclass
class Outcome:
    kind: str
    detail: str
    ms: int
    result: Optional[dict] = None


def result_text(result: Optional[dict], limit: int = 400) -> str:
    if not isinstance(result, dict):
        return ""
    parts = []
    for c in result.get("content") or []:
        if isinstance(c, dict):
            if c.get("type") == "text":
                parts.append(str(c.get("text") or ""))
            else:
                parts.append(f"[{c.get('type')}]")
    text = " ".join(" ".join(parts).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


class Session:
    def __init__(self, spec: ServerSpec, opener: Callable[[ServerSpec, float], McpClient], timeout: float):
        self.spec = spec
        self.opener = opener
        self.timeout = timeout
        self._client: Optional[McpClient] = None
        self.restarts = 0

    @property
    def client(self) -> McpClient:
        if self._client is None:
            self._client = self.opener(self.spec, self.timeout)
        return self._client

    def current(self) -> Optional[McpClient]:
        return self._client

    def reset(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None
            self.restarts += 1

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None


def attempt(session: Session, name: str, args: Any, timeout: Optional[float] = None) -> Outcome:
    started = time.monotonic()
    ms = lambda: int((time.monotonic() - started) * 1000)
    try:
        result = session.client.call_tool(name, args, timeout)
    except RpcError as e:
        kind = "rejected" if e.code == -32602 else "protocol_error"
        return Outcome(kind, f"JSON-RPC error {e.code}: {e.message[:200]}", ms())
    except McpTimeout as e:
        session.reset()
        return Outcome("timeout", str(e), ms())
    except ProtocolError as e:
        return Outcome("protocol_error", str(e), ms())
    except TransportError as e:
        session.reset()
        return Outcome("crash", str(e), ms())
    if not isinstance(result.get("content"), list):
        return Outcome("protocol_error", "the result has no content list", ms(), result)
    if result.get("isError") is True:
        return Outcome("tool_error", result_text(result, 200), ms(), result)
    return Outcome("ok", result_text(result, 200), ms(), result)


def probe_errors(session: Session, tools: List[dict], ctx: Context, limit: int = 25,
                 timeout: Optional[float] = None) -> Tuple[List[Finding], List[dict]]:
    findings: List[Finding] = []
    log: List[dict] = []
    targets = [t for t in tools if is_read_only(t)][:limit]
    for i, tool in enumerate(targets):
        ctx.check()
        name = str(tool.get("name"))
        schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {}
        ctx.progress(i, len(targets), f"probing {name}")
        closed = schema.get("additionalProperties") is False
        trials = [("empty arguments", {}, not fuzz.required(schema)),
                  ("wrong-typed arguments", fuzz.wrong_typed(schema), not fuzz.props(schema) and not closed)]
        seen = set()
        for label, args, valid in trials:
            out = attempt(session, name, args, timeout)
            log.append({"tool": name, "case": label, "kind": out.kind, "detail": out.detail, "ms": out.ms})
            rule = {"crash": "probe-crash", "timeout": "probe-timeout", "protocol_error": "probe-protocol-error",
                    "rejected": "probe-protocol-error"}.get(out.kind)
            if out.kind == "ok" and not valid:
                rule = "probe-invalid-accepted"
            if rule and rule not in seen:
                seen.add(rule)
                findings.append(Finding(rule, name, f"{label}: {out.detail or out.kind}"[:300]))
    ctx.progress(len(targets), len(targets), "probes done")
    return findings, log


def probe_auth(spec: ServerSpec, opener: Callable[[ServerSpec, float], McpClient],
               timeout: float) -> Tuple[List[Finding], str]:
    hidden = spec.secret_headers()
    if spec.kind != "http" or not hidden:
        return [], "skipped: no key or token was given"
    try:
        client = opener(spec.without_secrets(), timeout)
    except TransportError as e:
        if e.status in (401, 403):
            return [], f"refused without {', '.join(hidden)} (HTTP {e.status})"
        return [], f"could not connect without {', '.join(hidden)}: {e}"
    except Exception as e:
        return [], f"could not connect without {', '.join(hidden)}: {e}"
    try:
        tools = client.list_tools()
        what = f"listed {len(tools)} tool(s)"
    except TransportError as e:
        if e.status in (401, 403):
            return [], f"initialize answered, but tools/list was refused (HTTP {e.status})"
        what = "answered initialize"
    except Exception:
        what = "answered initialize"
    finally:
        client.close()
    return [Finding("auth-open", "(server)", f"without {', '.join(hidden)} it {what}")], "open: it answered without the key"


def run_fuzz(session: Session, tools: List[dict], ctx: Context, *, rounds: int = 10, include_changing: bool = False,
             seed: int = 7, timeout: Optional[float] = None) -> dict:
    targets = [t for t in tools if include_changing or is_read_only(t)]
    skipped = [str(t.get("name")) for t in tools if t not in targets]
    total = max(1, len(targets) * rounds)
    rows: List[dict] = []
    problems: List[dict] = []
    done = 0
    for tool in targets:
        name = str(tool.get("name"))
        schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {}
        tally: Dict[str, int] = {"ok": 0, "tool_error": 0, "rejected": 0, "protocol_error": 0, "timeout": 0,
                                 "crash": 0, "accepted_invalid": 0}
        slowest = 0
        for label, args, valid in fuzz.cases(schema, rounds, seed):
            ctx.check()
            ctx.progress(done, total, f"{name}: {label}")
            out = attempt(session, name, args, timeout)
            done += 1
            tally[out.kind] += 1
            slowest = max(slowest, out.ms)
            if out.kind == "ok" and not valid:
                tally["accepted_invalid"] += 1
            if out.kind in BAD or (out.kind == "rejected" and valid):
                problems.append({"tool": name, "case": label, "kind": out.kind, "detail": out.detail[:300],
                                 "args": _preview(args)})
        rows.append({"tool": name, "calls": sum(v for k, v in tally.items() if k != "accepted_invalid"),
                     "slowest_ms": slowest, **tally})
    ctx.progress(total, total, "fuzzing done")
    return {"tools": rows, "problems": problems, "skipped": skipped, "calls": done, "restarts": session.restarts,
            "rounds": rounds, "seed": seed}


def _preview(args: Any) -> str:
    text = json.dumps(args, ensure_ascii=False, default=str)
    return text if len(text) <= 160 else text[:159] + "…"
