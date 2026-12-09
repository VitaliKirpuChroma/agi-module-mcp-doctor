"""The app: the one object that answers every request of a module: /health,
/mcp with the key and, when the module has a page, the page, its files,
its own routes, and what the page's script leans on (a folder browser on
the module's computer, the background jobs)."""

import html
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .auth import KeyAuth
from .config import Config
from .jobs import Jobs
from .mcp import PARSE_ERROR, McpServer, progress_token
from .tools import Context, ToolError, ToolRegistry
from .web import EventWriter, HttpError, Request, Response, content_type, make_server

ASSETS = Path(__file__).resolve().parent / "assets"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'")
SHELL = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="agi-module" content="{id}">
<title>{title}</title>
<link rel="stylesheet" href="kit/kit.css">
<link rel="stylesheet" href="_agi/theme.css" id="agi-theme">
{styles}</head>
<body>
<header class="k-top">
<div class="k-top__title"><h1>{title}</h1><p id="k-subtitle">{subtitle}</p></div>
<div class="k-top__actions" id="k-actions"></div>
</header>
<nav class="k-tabs" id="k-tabs" hidden></nav>
<main class="k-main" id="app">{body}</main>
<div class="k-toasts" id="k-toasts" role="status" aria-live="polite"></div>
<script src="kit/kit.js"></script>
{scripts}</body>
</html>
"""
Route = Callable[[Request], Any]


def _compile(pattern: str) -> "re.Pattern[str]":
    out = ""
    for part in re.split(r"(\{[a-z_]+(?:\.\.\.)?\})", pattern.strip("/")):
        if part.startswith("{") and part.endswith("...}"):
            out += f"(?P<{part[1:-4]}>.+)"
        elif part.startswith("{"):
            out += f"(?P<{part[1:-1]}>[^/]+)"
        else:
            out += re.escape(part)
    return re.compile("^" + out + "$")


def _as_response(value: Any) -> Response:
    if isinstance(value, Response):
        return value
    if value is None:
        return Response(204)
    if isinstance(value, str):
        return Response.text(value)
    return Response.json(value)


def _static(root: Path, rel: str) -> Optional[Response]:
    root = Path(root).resolve()
    path = (root / rel).resolve()
    if root not in path.parents or not path.is_file():
        return None
    return Response(200, path.read_bytes(), content_type(path.name),
                    {"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})


def _drives() -> List[str]:
    if sys.platform != "win32":
        return ["/"]
    try:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
    except Exception:
        return ["C:\\"]
    return [chr(65 + i) + ":\\" for i in range(26) if mask & (1 << i)]


class App:
    def __init__(self, cfg: Config, tools: ToolRegistry, *, instructions: str = "",
                 jobs: Optional[Jobs] = None, max_body: int = 64 << 20):
        self.cfg = cfg
        self.tools = tools
        self.jobs = jobs
        self.max_body = max_body
        if jobs is not None and tools.find("get_job") is None:
            tools.extend(jobs.tools())
        self.mcp = McpServer(tools, cfg.module_id, cfg.version, title=cfg.name, instructions=instructions)
        self.auth = KeyAuth(cfg.key, cfg.module_id)
        self._health = {"ok": True, "module": cfg.module_id, "version": cfg.version}
        self._routes: List[Tuple[str, "re.Pattern[str]", Route]] = []
        self._page: Optional[Dict[str, Any]] = None
        if jobs is not None:
            self.route("GET", "api/_kit/jobs", lambda req: {"jobs": [j.snapshot() for j in jobs.all()]})
            self.route("GET", "api/_kit/jobs/{id}", lambda req: self._job(req).snapshot())
            self.route("POST", "api/_kit/jobs/{id}/cancel", self._job_cancel)

    def page(self, static_dir: Path, *, subtitle: str = "", body: str = "",
             scripts: Sequence[str] = ("app.js",), styles: Sequence[str] = ("app.css",),
             browse_files: bool = True) -> None:
        if not self.cfg.ui_path:
            raise ValueError('module.json has no "ui": add "ui": "/ui/" to give the module a page')
        self._page = {"dir": Path(static_dir), "subtitle": subtitle, "body": body,
                      "scripts": tuple(scripts), "styles": tuple(styles)}
        if browse_files:
            self.route("GET", "api/_kit/fs", self._fs)
        self.route("POST", "api/_kit/save", self._save)

    def route(self, method: str, pattern: str, handler: Optional[Route] = None):
        def add(fn: Route) -> Route:
            self._routes.append((method.upper(), _compile(pattern), fn))
            return fn
        return add(handler) if handler is not None else add

    def handle(self, req: Request) -> Response:
        if req.path == "/health":
            return Response.json(self._health)
        if not self.auth.allows(req.header("authorization"), req.header("cookie")):
            if req.method == "GET" and self.auth.allows_key(req.arg("key")):
                return Response.redirect(req.path, {"Set-Cookie": self.auth.cookie()})
            return Response.error(401, "send the module's key: Authorization: Bearer <AGI_MODULE_KEY>")
        if req.path == "/mcp":
            if req.method != "POST":
                return Response(405, headers={"Allow": "POST"})
            return self._mcp(req)
        root = self.cfg.ui_path or "/"
        if self.cfg.ui_path and req.path == root.rstrip("/"):
            return Response.redirect(root)
        if req.path.startswith(root):
            try:
                found = self._under(req, req.path[len(root):])
            except HttpError as e:
                return Response.error(e.status, e.message)
            except ToolError as e:
                return Response.error(400, str(e))
            if found is not None:
                return found
        return Response.error(404, "not found")

    def _under(self, req: Request, rel: str) -> Optional[Response]:
        for method, pattern, handler in self._routes:
            match = pattern.match(rel.strip("/"))
            if match and method == req.method:
                req.params = dict(match.groupdict())
                return _as_response(handler(req))
        if req.method != "GET" or self._page is None:
            return None
        if rel == "":
            return self._index()
        if rel == "_agi/theme.css":
            return Response(200, b"", "text/css; charset=utf-8", {"Cache-Control": "no-store"})
        if rel.startswith("kit/"):
            return _static(ASSETS, rel[4:])
        if rel.startswith("static/"):
            return _static(self._page["dir"], rel[7:])
        return None

    def _index(self) -> Response:
        page = self._page
        have = lambda name: (page["dir"] / name).is_file()
        styles = "".join(f'<link rel="stylesheet" href="static/{html.escape(s)}">\n' for s in page["styles"] if have(s))
        scripts = "".join(f'<script src="static/{html.escape(s)}"></script>\n' for s in page["scripts"] if have(s))
        text = (SHELL.replace("{id}", html.escape(self.cfg.module_id))
                .replace("{title}", html.escape(self.cfg.name))
                .replace("{subtitle}", html.escape(page["subtitle"]))
                .replace("{styles}", styles).replace("{scripts}", scripts)
                .replace("{body}", page["body"]))
        response = Response.html(text)
        response.headers.update({"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff",
                                 "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})
        return response

    def _mcp(self, req: Request) -> Response:
        try:
            payload = json.loads(req.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return Response.json(PARSE_ERROR, 400)
        token = progress_token(payload)
        if token is not None and "text/event-stream" in req.header("accept"):
            return Response(200, stream=self._streamed(payload, token, req.cancelled))
        answer = self.mcp.answer(payload, Context(is_cancelled=req.cancelled))
        return Response(202) if answer is None else Response.json(answer)

    def _streamed(self, payload: dict, token: Any, cancelled: Callable[[], bool]) -> Callable[[EventWriter], None]:
        def run(writer: EventWriter) -> None:
            last = {"at": 0.0, "progress": 0.0}
            lock = threading.Lock()

            def on_progress(done: float, total: Optional[float], message: str) -> None:
                now = time.monotonic()
                with lock:
                    if now - last["at"] < 0.3:
                        return
                    last["at"] = now
                    value = float(done or 0)
                    if value <= last["progress"]:
                        value = round(last["progress"] + 0.001, 3)
                    last["progress"] = value
                params: Dict[str, Any] = {"progressToken": token,
                                          "progress": int(value) if value == int(value) else value}
                if total is not None:
                    params["total"] = total
                if message:
                    params["message"] = message
                writer.send({"jsonrpc": "2.0", "method": "notifications/progress", "params": params})

            ctx = Context(on_progress, lambda: writer.closed or cancelled())
            writer.send(self.mcp.handle(payload, ctx))
        return run

    def _job(self, req: Request):
        job = self.jobs.get(req.params["id"])
        if job is None:
            raise HttpError(404, f"no job {req.params['id']}")
        return job

    def _job_cancel(self, req: Request) -> dict:
        job = self._job(req)
        job.cancel()
        return job.snapshot()

    def save_file(self, name: str, data: bytes) -> Path:
        clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(name or "file").name).strip(" .") or "file"
        folder = self.cfg.out_dir()
        path = folder / clean
        stem, suffix, n = path.stem, path.suffix, 2
        while path.exists():
            path = folder / f"{stem} ({n}){suffix}"
            n += 1
        path.write_bytes(data)
        return path

    def _save(self, req: Request) -> dict:
        if not req.body:
            raise HttpError(400, "nothing to save: send the file's bytes as the body")
        path = self.save_file(req.arg("name"), req.body)
        return {"path": str(path), "name": path.name, "size": len(req.body)}

    def _fs(self, req: Request) -> dict:
        raw = req.arg("path").strip().strip('"')
        try:
            path = Path(raw).expanduser() if raw else Path.home()
            if path.is_file():
                path = path.parent
            path = path.resolve()
            if not path.is_dir():
                raise HttpError(404, f"there is no folder {raw}")
            dirs, files = [], []
            with os.scandir(path) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir():
                            dirs.append(entry.name)
                        elif entry.is_file():
                            files.append((entry.name, entry.stat().st_size))
                    except OSError:
                        continue
        except OSError as e:
            raise HttpError(403, f"cannot open {raw}: {e.strerror or e}") from None
        dirs.sort(key=str.lower)
        files.sort(key=lambda f: f[0].lower())
        roots = [{"name": "Home", "path": str(Path.home())}]
        if self.cfg.work_dir:
            roots.append({"name": "Work folder", "path": str(self.cfg.work_dir)})
        roots += [{"name": d, "path": d} for d in _drives()]
        return {
            "path": str(path), "parent": str(path.parent) if path.parent != path else "", "roots": roots,
            "dirs": [{"name": n, "path": str(path / n)} for n in dirs[:2000]],
            "files": [{"name": n, "path": str(path / n), "size": s} for n, s in files[:2000]]
            if req.arg("files") == "1" else [],
        }


def serve(app: App, host: str = "127.0.0.1") -> None:
    cfg = app.cfg
    try:
        server = make_server(app, host)
    except OSError as e:
        print(f"{cfg.module_id}: cannot listen on {host}:{cfg.port}: {e}", flush=True)
        raise SystemExit(1) from None
    print(f"{cfg.module_id} {cfg.version} listening on {host}:{cfg.port}", flush=True)
    if cfg.alone:
        print("Run by hand, without the AGI: a key was made up for this run.", flush=True)
        print(f"Its tools: POST http://{host}:{cfg.port}/mcp with Authorization: Bearer {cfg.key}", flush=True)
    if cfg.alone and cfg.ui_path:
        print(f"Its page: http://{host}:{cfg.port}{cfg.ui_path}?key={cfg.key}", flush=True)
    elif cfg.ui_path:
        print(f"Its page in a browser: http://{host}:{cfg.port}{cfg.ui_path}?key=<its key>", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
