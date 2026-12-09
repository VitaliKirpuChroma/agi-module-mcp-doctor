"""The doctor: what every tool and the page ask for, in one place. It
saves servers, connects to them, lints and grades them, calls and fuzzes
their tools, snapshots and compares them, writes reports, and tells the
AGI when a server changed or its grade dropped."""

import json
import re
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from kit import Config, Context, ToolError

from . import report as reports
from . import snapshot as snaps
from .client import FAILURES, McpClient, ServerSpec, normal_url, open_client, split_command
from .lint import is_destructive, is_read_only, lint_tools
from .probes import Outcome, Session, attempt, probe_auth, probe_errors, run_fuzz
from .rules import Finding, by_rule, counts, grade_rank, score
from .store import DoctorStore

NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")


def slug(text: str) -> str:
    text = re.sub(r"[^a-z0-9_.-]+", "-", (text or "").lower()).strip("-.")
    return text[:40] or "server"


def kind_of(tool: dict) -> str:
    if is_read_only(tool):
        return "read-only"
    if is_destructive(tool):
        return "destructive" if (tool.get("annotations") or {}).get("destructiveHint") is True \
            else "unmarked (treated as destructive)"
    return "changes things"


def failure(e: Exception) -> str:
    return f"{type(e).__name__.replace('McpTimeout', 'Timeout')}: {e}"


class Doctor:
    def __init__(self, cfg: Config, store: DoctorStore, agi: Any,
                 opener: Callable[[ServerSpec, float], McpClient] = open_client):
        self.cfg = cfg
        self.store = store
        self.agi = agi
        self.opener = opener
        self.timeout = max(1.0, cfg.number("timeout_seconds", 20))
        self.budget = int(cfg.number("token_budget", 8000))
        self.try_unauth = cfg.flag("probe_unauthenticated", True)
        self.watch_minutes = max(0.0, cfg.number("watch_minutes", 0))
        self.last_watch: Optional[float] = None
        self._stop = threading.Event()

    def spec(self, *, name: str = "", url: str = "", command: str = "", headers: Optional[Dict[str, str]] = None,
             key: str = "", cwd: str = "", env: Optional[Dict[str, str]] = None) -> ServerSpec:
        url, command = (url or "").strip(), (command or "").strip()
        if bool(url) == bool(command):
            raise ToolError("give either url (an HTTP MCP server) or command (a stdio server to start), not both")
        heads = {str(k).strip(): str(v) for k, v in (headers or {}).items() if str(k).strip()}
        if key:
            heads["Authorization"] = key if key.lower().startswith(("bearer ", "basic ")) else "Bearer " + key
        if url:
            try:
                url = normal_url(url)
            except ValueError as e:
                raise ToolError(str(e)) from None
            parts = urllib.parse.urlsplit(url)
            guess = parts.hostname or "server"
            if parts.port and guess in ("127.0.0.1", "localhost"):
                guess = f"local-{parts.port}"
            spec = ServerSpec(slug(name or guess), "http", url=url, headers=heads)
        else:
            argv = split_command(command)
            if not argv:
                raise ToolError("command is empty")
            words = [a for a in argv[1:] if not a.startswith("-")]
            telling = [w for w in words if re.search(r"(\.(py|js|mjs|ts|exe)$|[/\\@]|mcp)", w, re.I)]
            guess = Path((telling or words or argv)[0]).stem
            spec = ServerSpec(slug(name or guess), "stdio", command=argv, cwd=cwd, headers={},
                              env={str(k): str(v) for k, v in (env or {}).items()})
        if not NAME.match(spec.name):
            raise ToolError(f"'{name}' cannot be a server name: use 1-40 of a-z, 0-9, '-', '_' and '.'")
        return spec

    def server(self, name: str) -> dict:
        found = self.store.server((name or "").strip())
        if found is None:
            known = ", ".join(s["name"] for s in self.store.servers()) or "none yet"
            raise ToolError(f"No saved server '{name}'. Saved: {known}. Call inspect_server with its url or command "
                            f"to add it.")
        return found

    def connect(self, spec: ServerSpec) -> McpClient:
        try:
            return self.opener(spec, self.timeout)
        except FAILURES as e:
            raise ToolError(f"Could not connect to {spec.target()}: {failure(e)}") from None

    def inspect(self, spec: ServerSpec) -> dict:
        client = self.connect(spec)
        try:
            tools = client.list_tools()
            prompts, resources, notes = [], [], list(client.transport.notes)
            for what, fn in (("prompts", client.list_prompts), ("resources", client.list_resources)):
                try:
                    (prompts if what == "prompts" else resources).extend(fn())
                except FAILURES as e:
                    notes.append(f"{what}/list failed: {failure(e)}")
            info = {"serverInfo": client.server_info, "capabilities": client.capabilities,
                    "instructions": client.instructions, "protocolVersion": client.protocol_version,
                    "notes": notes + [n for n in client.transport.notes if n not in notes],
                    "session": bool(getattr(client.transport, "session_id", None)),
                    "stderr": list(getattr(client.transport, "stderr", []))[-20:]}
        except FAILURES as e:
            raise ToolError(f"{spec.target()} connected but failed while listing: {failure(e)}") from None
        finally:
            client.close()
        self.store.save_server(spec, info, tools, prompts, resources)
        return self.server(spec.name)

    def lint(self, name: str, ctx: Context, probes: bool = True) -> dict:
        server = self.server(name)
        spec: ServerSpec = server["spec"]
        session = Session(spec, self.opener, self.timeout)
        ctx.progress(0, None, "connecting")
        try:
            try:
                first = session.client
                tools = first.list_tools()
            except FAILURES as e:
                raise ToolError(f"Could not reach {spec.target()}: {failure(e)}") from None
            notes = list(first.transport.notes)
            findings, stats = lint_tools(tools, prefix=spec.name, instructions=first.instructions,
                                         capabilities=first.capabilities, budget=self.budget)
            log: List[dict] = []
            auth = ""
            if probes:
                more, log = probe_errors(session, tools, ctx, timeout=min(self.timeout, 15))
                findings += more
                if self.try_unauth:
                    ctx.progress(1, 1, "trying without the key")
                    more, auth = probe_auth(spec, self.opener, min(self.timeout, 10))
                    findings += more
            for client in (first, session.current()):
                if client is not None:
                    notes += [n for n in client.transport.notes if n not in notes]
        finally:
            session.close()
        findings += [Finding("protocol-noise", "(server)", n) for n in notes]
        value, grade = score(findings)
        previous = self.store.grades(spec.name, 1)
        data = {"findings": [f.to_dict() for f in findings], "counts": counts(findings), "stats": stats,
                "probes": log, "auth": auth, "probed": probes}
        rid = self.store.add_report(spec.name, value, grade, data)
        self.store.update_tools(spec.name, tools)
        if previous and grade_rank(grade) > grade_rank(previous[0]["grade"]):
            self.agi.event("grade_dropped", f"{spec.name}: grade {previous[0]['grade']} → {grade} ({value}/100)",
                           key=spec.name, name=spec.name)
        return {"id": rid, "server": spec.name, "score": value, "grade": grade,
                "previous": previous[0]["grade"] if previous else "", **data}

    def latest_report(self, name: str) -> Optional[dict]:
        got = self.store.reports(self.server(name)["name"], 1)
        return got[0] if got else None

    def find_tool(self, server: dict, tool: str) -> dict:
        for t in server["tools"]:
            if t.get("name") == tool:
                return t
        names = ", ".join(str(t.get("name")) for t in server["tools"][:30]) or "none listed"
        raise ToolError(f"'{server['name']}' has no tool '{tool}' (as last listed). Its tools: {names}. "
                        f"Call inspect_server again if it changed.")

    def call(self, name: str, tool: str, args: Any, confirm: bool = False) -> Tuple[dict, str, Outcome]:
        server = self.server(name)
        definition = self.find_tool(server, tool)
        kind = kind_of(definition)
        if is_destructive(definition) and not confirm:
            raise ToolError(f"Not run: {tool} on {server['name']} is {kind}. Ask the person, then call call_tool "
                            f"again with confirm: true.")
        session = Session(server["spec"], self.opener, self.timeout)
        try:
            try:
                session.client
            except FAILURES as e:
                raise ToolError(f"Could not connect to {server['spec'].target()}: {failure(e)}") from None
            out = attempt(session, tool, args if args is not None else {})
        finally:
            session.close()
        return definition, kind, out

    def fuzz(self, name: str, ctx: Context, rounds: int = 10, include_changing: bool = False,
             only: Optional[List[str]] = None) -> dict:
        server = self.server(name)
        tools = server["tools"]
        if only:
            tools = [self.find_tool(server, t) for t in only]
        session = Session(server["spec"], self.opener, min(self.timeout, 15))
        try:
            try:
                session.client
            except FAILURES as e:
                raise ToolError(f"Could not connect to {server['spec'].target()}: {failure(e)}") from None
            result = run_fuzz(session, tools, ctx, rounds=rounds, include_changing=include_changing,
                              timeout=min(self.timeout, 15))
        finally:
            session.close()
        result["server"] = server["name"]
        result["id"] = self.store.add_fuzz(server["name"], result)
        return result

    def snapshot(self, name: str) -> Tuple[dict, Optional[dict]]:
        server = self.server(name)
        spec: ServerSpec = server["spec"]
        client = self.connect(spec)
        try:
            tools = client.list_tools()
        except FAILURES as e:
            raise ToolError(f"Could not list the tools of {spec.target()}: {failure(e)}") from None
        finally:
            client.close()
        snap = snaps.make(tools)
        before = self.store.snapshot(spec.name)
        diff = snaps.compare(before, snap) if before else None
        change = "first snapshot" if diff is None else snaps.summary(diff)
        sid = self.store.add_snapshot(spec.name, snap, change)
        self.store.update_tools(spec.name, tools)
        if diff is not None and not diff["same"]:
            warn = " (new hidden-instruction smells)" if snaps.risky(diff) else ""
            self.agi.event("server_changed", f"{spec.name}: {change}{warn}", key=spec.name, name=spec.name)
        return self.store.snapshot(spec.name, sid), diff

    def compare(self, name: str, from_id: Optional[int] = None, to_id: Optional[int] = None) -> Tuple[dict, dict, dict]:
        server = self.server(name)
        new = self.store.snapshot(server["name"], to_id) if to_id else self.store.snapshot(server["name"])
        if new is None:
            raise ToolError(f"'{server['name']}' has no snapshot" + (f" {to_id}" if to_id else "") +
                            ". Call snapshot_server first.")
        old = self.store.snapshot(server["name"], from_id) if from_id else self.store.snapshot(server["name"], before=new["id"])
        if old is None:
            raise ToolError(f"'{server['name']}' has only one snapshot (#{new['id']}) to compare: call snapshot_server "
                            f"again later, or give from_id.")
        return old, new, snaps.compare(old, new)

    def export(self, name: str, folder: Optional[Path] = None) -> List[str]:
        server = self.server(name)
        rep = self.latest_report(server["name"])
        if rep is None:
            raise ToolError(f"'{server['name']}' has no lint report yet: call lint_server first.")
        out = Path(folder) if folder else self.cfg.out_dir()
        out.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M", time.localtime(rep["created"]))
        base = out / f"{server['name']}-{stamp}"
        files = {".md": reports.markdown(server, rep), ".html": reports.page(server, rep),
                 ".json": reports.as_json(server, rep), "-badge.svg": reports.badge(rep["grade"], rep["score"])}
        written = []
        for suffix, text in files.items():
            path = Path(str(base) + suffix)
            path.write_text(text, encoding="utf-8")
            written.append(str(path))
        return written

    def status(self) -> dict:
        servers = self.store.servers()
        return {"servers": len(servers), "watched": self.store.watched(), "watch_minutes": self.watch_minutes,
                "last_watch": self.last_watch, "timeout": self.timeout, "budget": self.budget,
                "grades": {s["name"]: s["grade"] for s in servers if s["grade"]}}

    def watch_once(self) -> List[Tuple[str, str]]:
        changes = []
        for name in self.store.watched():
            if self._stop.is_set():
                break
            try:
                _, diff = self.snapshot(name)
                if diff is not None and not diff["same"]:
                    changes.append((name, snaps.summary(diff)))
            except ToolError as e:
                print(f"watch: {name}: {e}", flush=True)
        self.last_watch = time.time()
        return changes

    def start_watching(self) -> Optional[threading.Thread]:
        if self.watch_minutes <= 0:
            return None

        def loop() -> None:
            while not self._stop.wait(self.watch_minutes * 60):
                self.watch_once()
        thread = threading.Thread(target=loop, name="mcp-doctor-watch", daemon=True)
        thread.start()
        return thread

    def stop(self) -> None:
        self._stop.set()


def grouped(report: dict) -> List[dict]:
    return by_rule(report.get("findings") or [])


def compact(value: Any, limit: int = 4000) -> str:
    text = json.dumps(value, ensure_ascii=False, indent=1, default=str)
    return text if len(text) <= limit else text[:limit - 1] + "…"
