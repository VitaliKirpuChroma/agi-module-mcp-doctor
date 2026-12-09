"""Transports an MCP client talks through: Streamable HTTP (JSON or SSE
answers, the Mcp-Session-Id it hands out, any extra headers such as
Authorization) and stdio (a spawned command speaking newline-delimited
JSON-RPC, its stderr kept as a log, killed when it hangs)."""

import collections
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from . import sse

LOOPBACK = ("127.0.0.1", "localhost", "::1", "[::1]")


class TransportError(Exception):
    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


class McpTimeout(Exception):
    pass


class ProtocolError(Exception):
    pass


def is_response(msg: Any) -> bool:
    return isinstance(msg, dict) and "id" in msg and ("result" in msg or "error" in msg) and "method" not in msg


def is_request(msg: Any) -> bool:
    return isinstance(msg, dict) and "method" in msg and "id" in msg


def answer_for(msg: dict) -> dict:
    if msg.get("method") == "ping":
        return {"jsonrpc": "2.0", "id": msg.get("id"), "result": {}}
    return {"jsonrpc": "2.0", "id": msg.get("id"),
            "error": {"code": -32601, "message": f"mcp-doctor does not offer {msg.get('method')}"}}


class Transport:
    kind = ""

    def __init__(self):
        self.log: "collections.deque[str]" = collections.deque(maxlen=400)
        self.notes: List[str] = []
        self.notifications: List[dict] = []
        self.protocol_version = ""

    def note(self, text: str) -> None:
        if text not in self.notes and len(self.notes) < 50:
            self.notes.append(text)

    def request(self, msg: dict, timeout: float) -> dict:
        raise NotImplementedError

    def notify(self, msg: dict, timeout: float) -> None:
        raise NotImplementedError

    def close(self) -> None:
        pass


class HttpTransport(Transport):
    kind = "http"

    def __init__(self, url: str, headers: Optional[Dict[str, str]] = None):
        super().__init__()
        self.url = url
        self.headers = dict(headers or {})
        self.session_id: Optional[str] = None
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        handlers = [urllib.request.ProxyHandler({})] if host in LOOPBACK else []
        self._opener = urllib.request.build_opener(*handlers)

    def _head(self) -> Dict[str, str]:
        head = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                "User-Agent": "mcp-doctor"}
        head.update(self.headers)
        if self.session_id:
            head["Mcp-Session-Id"] = self.session_id
        if self.protocol_version:
            head["MCP-Protocol-Version"] = self.protocol_version
        return head

    def _open(self, method: str, body: Optional[bytes], timeout: float):
        req = urllib.request.Request(self.url, data=body, method=method, headers=self._head())
        started = time.monotonic()
        try:
            res = self._opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            text = ""
            try:
                text = e.read(2000).decode("utf-8", "replace")
            except Exception:
                pass
            self.log.append(f"{method} {e.code} {int((time.monotonic() - started) * 1000)} ms {text[:200]}")
            if e.code in (401, 403):
                raise TransportError(f"the server refused the request ({e.code}): it needs a key or token "
                                     f"(pass headers or key)", e.code) from None
            if e.code == 404 and self.session_id:
                raise TransportError("the server no longer knows this session (404): connect again", 404) from None
            raise TransportError(f"the server answered HTTP {e.code}: {text[:300] or e.reason}", e.code) from None
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", e)
            if isinstance(reason, TimeoutError) or "timed out" in str(reason):
                raise McpTimeout(f"no answer from {self.url} within {timeout:g} s") from None
            raise TransportError(f"cannot reach {self.url}: {reason}") from None
        except TimeoutError:
            raise McpTimeout(f"no answer from {self.url} within {timeout:g} s") from None
        except OSError as e:
            raise TransportError(f"cannot reach {self.url}: {e}") from None
        self.log.append(f"{method} {res.status} {res.headers.get('Content-Type', '')} "
                        f"{int((time.monotonic() - started) * 1000)} ms")
        return res

    def _keep_session(self, res) -> None:
        sid = res.headers.get("Mcp-Session-Id")
        if sid and not self.session_id:
            self.session_id = sid.strip()
            if not all(0x21 <= ord(c) <= 0x7E for c in self.session_id):
                self.note("its Mcp-Session-Id has characters outside visible ASCII")

    def request(self, msg: dict, timeout: float) -> dict:
        body = json.dumps(msg).encode("utf-8")
        deadline = time.monotonic() + timeout
        res = self._open("POST", body, timeout)
        try:
            self._keep_session(res)
            kind = (res.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if res.status == 202 or res.status == 204:
                raise ProtocolError(f"it answered {msg.get('method')} with HTTP {res.status} and no result")
            if kind == "text/event-stream":
                return self._from_stream(res, msg.get("id"), deadline)
            raw = res.read()
            if kind != "application/json":
                self.note(f"it answered with Content-Type '{kind or 'none'}' instead of application/json")
            try:
                got = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise ProtocolError(f"its answer to {msg.get('method')} is not JSON: {raw[:120]!r}") from None
            for one in got if isinstance(got, list) else [got]:
                if is_response(one) and one.get("id") == msg.get("id"):
                    return one
            raise ProtocolError(f"its answer to {msg.get('method')} has no response with id {msg.get('id')}")
        finally:
            res.close()

    def _from_stream(self, res, mid: Any, deadline: float) -> dict:
        def chunks():
            while True:
                if time.monotonic() > deadline:
                    raise McpTimeout("the event stream did not bring the answer in time")
                try:
                    chunk = res.read1(65536)
                except TimeoutError:
                    raise McpTimeout("the event stream did not bring the answer in time") from None
                except OSError as e:
                    raise TransportError(f"the event stream broke: {e}") from None
                if not chunk:
                    return
                yield chunk
        for event in sse.events(sse.split_lines(chunks())):
            if event.event not in ("message", ""):
                continue
            try:
                got = json.loads(event.data)
            except ValueError:
                self.note("its event stream carried data that is not JSON")
                continue
            for one in got if isinstance(got, list) else [got]:
                if is_response(one):
                    if one.get("id") == mid:
                        return one
                elif is_request(one):
                    self._reply(answer_for(one))
                elif isinstance(one, dict) and "method" in one:
                    if len(self.notifications) < 200:
                        self.notifications.append(one)
        raise ProtocolError("its event stream ended without the answer")

    def _reply(self, msg: dict) -> None:
        try:
            self._open("POST", json.dumps(msg).encode("utf-8"), 5).close()
        except Exception as e:
            self.log.append(f"could not answer the server's request: {e}")

    def notify(self, msg: dict, timeout: float) -> None:
        res = self._open("POST", json.dumps(msg).encode("utf-8"), timeout)
        try:
            self._keep_session(res)
            if res.status not in (200, 202, 204):
                self.note(f"it answered the notification {msg.get('method')} with HTTP {res.status}, not 202")
            elif res.status == 200:
                self.note(f"it answered the notification {msg.get('method')} with 200, not 202 Accepted")
            res.read()
        finally:
            res.close()

    def close(self) -> None:
        if not self.session_id:
            return
        try:
            self._open("DELETE", None, 3).close()
        except Exception:
            pass


def _kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(5)
    except Exception:
        pass


def resolve(argv: List[str]) -> List[str]:
    if not argv:
        raise TransportError("no command to start")
    found = shutil.which(argv[0])
    return [found or argv[0]] + list(argv[1:])


class StdioTransport(Transport):
    kind = "stdio"

    def __init__(self, argv: List[str], cwd: str = "", env: Optional[Dict[str, str]] = None):
        super().__init__()
        self.argv = resolve(list(argv))
        merged = dict(os.environ)
        merged.update({str(k): str(v) for k, v in (env or {}).items()})
        merged.setdefault("PYTHONUNBUFFERED", "1")
        merged.setdefault("PYTHONIOENCODING", "utf-8")
        try:
            self.proc = subprocess.Popen(
                self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=cwd or None, env=merged, bufsize=0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)
        except OSError as e:
            raise TransportError(f"cannot start {' '.join(argv)}: {e.strerror or e}") from None
        self.stderr: "collections.deque[str]" = collections.deque(maxlen=300)
        self.noise: List[str] = []
        self._answers: Dict[Any, dict] = {}
        self._cond = threading.Condition()
        self._write_lock = threading.Lock()
        threading.Thread(target=self._read_out, daemon=True, name="mcp-stdout").start()
        threading.Thread(target=self._read_err, daemon=True, name="mcp-stderr").start()

    def _read_out(self) -> None:
        for raw in iter(self.proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                if len(self.noise) < 50:
                    self.noise.append(line[:300])
                self.note("it writes lines to stdout that are not JSON-RPC (logs belong on stderr)")
                continue
            for one in msg if isinstance(msg, list) else [msg]:
                if is_response(one):
                    with self._cond:
                        self._answers[one.get("id")] = one
                        self._cond.notify_all()
                elif is_request(one):
                    self._write(answer_for(one))
                elif isinstance(one, dict) and "method" in one and len(self.notifications) < 200:
                    self.notifications.append(one)
        with self._cond:
            self._cond.notify_all()

    def _read_err(self) -> None:
        for raw in iter(self.proc.stderr.readline, b""):
            self.stderr.append(raw.decode("utf-8", "replace").rstrip())

    def _write(self, msg: dict) -> None:
        data = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
        with self._write_lock:
            try:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
            except (OSError, ValueError):
                raise TransportError(self._ended("its process ended")) from None

    def _ended(self, what: str) -> str:
        code = self.proc.poll()
        tail = " | ".join(list(self.stderr)[-3:])
        return f"{what}" + (f" (exit code {code})" if code is not None else "") + (f"; its stderr: {tail[:400]}" if tail else "")

    def alive(self) -> bool:
        return self.proc.poll() is None

    def request(self, msg: dict, timeout: float) -> dict:
        mid = msg.get("id")
        self._write(msg)
        deadline = time.monotonic() + timeout
        with self._cond:
            while mid not in self._answers:
                if self.proc.poll() is not None and mid not in self._answers:
                    self._cond.wait(0.2)
                    if mid in self._answers:
                        break
                    raise TransportError(self._ended(f"its process ended before answering {msg.get('method')}"))
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._cond.wait(min(left, 0.25))
            answer = self._answers.pop(mid, None)
        if answer is None:
            _kill_tree(self.proc)
            raise McpTimeout(f"no answer to {msg.get('method')} within {timeout:g} s: the process was stopped")
        return answer

    def notify(self, msg: dict, timeout: float) -> None:
        self._write(msg)

    def close(self) -> None:
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(2)
        except Exception:
            pass
        _kill_tree(self.proc)
        for stream in (self.proc.stdout, self.proc.stderr):
            try:
                stream.close()
            except Exception:
                pass
