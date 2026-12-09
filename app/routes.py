"""The page's JSON routes: servers and their tools, calls from the page,
lint and fuzz jobs, the latest report and badge, snapshots and diffs,
and exports."""

from typing import Any

from kit import App, HttpError, Jobs, Request, Response, Result, ToolError

from . import report as reports
from .doctor import Doctor, grouped, kind_of
from .lint import tokens
from .probes import result_text
from .tools.calling import render


def _row(s: dict) -> dict:
    return {"name": s["name"], "kind": s["spec"].kind, "target": s["spec"].target(), "tools": len(s["tools"]),
            "grade": s["grade"], "score": s["score"], "snapshots": s["snapshots"], "checked": s["checked"],
            "linted": s["linted"]}


def _detail(s: dict) -> dict:
    tools = [{**t, "_kind": kind_of(t), "_tokens": tokens(t)} for t in s["tools"]]
    return {**_row(s), "spec": s["spec"].public(), "info": s["info"], "tools": tools, "prompts": s["prompts"],
            "resources": s["resources"]}


class Routes:
    def __init__(self, app: App, doctor: Doctor, jobs: Jobs):
        self.d = doctor
        self.jobs = jobs
        r = app.route
        r("GET", "api/servers", lambda req: [_row(s) for s in doctor.store.servers()])
        r("POST", "api/servers", self.add)
        r("GET", "api/servers/{name}", lambda req: _detail(doctor.server(req.params["name"])))
        r("DELETE", "api/servers/{name}", self.delete)
        r("POST", "api/servers/{name}/refresh", self.refresh)
        r("POST", "api/servers/{name}/call", self.call)
        r("POST", "api/servers/{name}/lint", self.lint)
        r("GET", "api/servers/{name}/report", self.report)
        r("GET", "api/servers/{name}/badge.svg", self.badge)
        r("GET", "api/servers/{name}/snapshots", lambda req: doctor.store.snapshots(doctor.server(req.params["name"])["name"]))
        r("POST", "api/servers/{name}/snapshot", self.snapshot)
        r("GET", "api/servers/{name}/diff", self.diff)
        r("POST", "api/servers/{name}/export", self.export)
        r("POST", "api/servers/{name}/fuzz", self.fuzz)
        r("GET", "api/servers/{name}/fuzz", lambda req: doctor.store.last_fuzz(doctor.server(req.params["name"])["name"]) or {})

    @staticmethod
    def _body(req: Request) -> dict:
        body = req.json()
        if body is None:
            return {}
        if not isinstance(body, dict):
            raise HttpError(400, "send a JSON object")
        return body

    def add(self, req: Request) -> Any:
        b = self._body(req)
        spec = self.d.spec(name=str(b.get("name") or ""), url=str(b.get("url") or ""),
                           command=str(b.get("command") or ""), key=str(b.get("key") or ""),
                           headers=b.get("headers") if isinstance(b.get("headers"), dict) else None,
                           cwd=str(b.get("cwd") or ""), env=b.get("env") if isinstance(b.get("env"), dict) else None)
        return _detail(self.d.inspect(spec))

    def delete(self, req: Request) -> Any:
        name = self.d.server(req.params["name"])["name"]
        return {"deleted": self.d.store.delete_server(name)}

    def refresh(self, req: Request) -> Any:
        return _detail(self.d.inspect(self.d.server(req.params["name"])["spec"]))

    def call(self, req: Request) -> Any:
        b = self._body(req)
        args = b.get("arguments")
        if args is not None and not isinstance(args, dict):
            raise HttpError(400, "arguments must be a JSON object")
        definition, kind, out = self.d.call(req.params["name"], str(b.get("tool") or ""), args or {},
                                            bool(b.get("confirm")))
        return {"kind": kind, "outcome": out.kind, "ms": out.ms, "detail": out.detail, "result": out.result,
                "text": result_text(out.result, 20000)}

    def lint(self, req: Request) -> Any:
        name = self.d.server(req.params["name"])["name"]
        probes = self._body(req).get("probes", True) is not False

        def work(ctx) -> Result:
            rep = self.d.lint(name, ctx, probes=probes)
            return Result(f"Grade {rep['grade']} ({rep['score']}/100)")
        return {"job": self.jobs.start("lint", f"Lint {name}", work).id}

    def report(self, req: Request) -> Any:
        s = self.d.server(req.params["name"])
        rep = self.d.latest_report(s["name"])
        if rep is None:
            return {"server": s["name"], "report": None, "grades": []}
        return {"server": s["name"], "report": {**rep, "groups": grouped(rep)}, "grades": self.d.store.grades(s["name"])}

    def badge(self, req: Request) -> Response:
        s = self.d.server(req.params["name"])
        return Response(200, reports.badge(s["grade"], s["score"]).encode("utf-8"), "image/svg+xml",
                        {"Cache-Control": "no-store"})

    def snapshot(self, req: Request) -> Any:
        snap, diff = self.d.snapshot(req.params["name"])
        return {"id": snap["id"], "digest": snap["digest"], "tools": len(snap["hashes"]), "diff": diff}

    def diff(self, req: Request) -> Any:
        a = req.int_arg("from", 0, 0) or None
        b = req.int_arg("to", 0, 0) or None
        try:
            old, new, diff = self.d.compare(req.params["name"], a, b)
        except ToolError as e:
            raise HttpError(404, str(e)) from None
        meta = lambda s: {"id": s["id"], "created": s["created"], "digest": s["digest"], "tools": len(s["hashes"])}
        return {"from": meta(old), "to": meta(new), "diff": diff}

    def export(self, req: Request) -> Any:
        return {"files": self.d.export(req.params["name"])}

    def fuzz(self, req: Request) -> Any:
        name = self.d.server(req.params["name"])["name"]
        b = self._body(req)
        rounds = max(1, min(50, int(b.get("rounds") or 10)))
        changing = bool(b.get("include_changing"))

        def work(ctx) -> Result:
            return Result(render(self.d.fuzz(name, ctx, rounds, changing)))
        return {"job": self.jobs.start("fuzz", f"Fuzz {name}", work).id}
