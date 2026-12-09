"""The tools that grade a server and write its report: lint_server and
export_report."""

from pathlib import Path
from typing import Any

from kit import Context, Jobs, Result, Tool, ToolError, boolean, integer, obj, string
from kit.text import clip, lines, more, table

from ..doctor import Doctor, grouped
from .servers import SERVER


def summary(rep: dict, limit: int = 30, offset: int = 0) -> str:
    c = rep["counts"]
    was = f" Was {rep['previous']}." if rep.get("previous") and rep["previous"] != rep["grade"] else ""
    head = (f"Grade {rep['grade']} ({rep['score']}/100) for '{rep['server']}': {c['critical']} critical, "
            f"{c['error']} errors, {c['warning']} warnings, {c['info']} info; {rep['stats']['tools']} tools, about "
            f"{rep['stats']['tokens']:,} tokens.{was}")
    findings = rep["findings"]
    rows = [{"sev": f["severity"], "rule": f["rule"], "tool": f["tool"], "what": clip(f["message"], 110)}
            for f in findings[offset:offset + limit]]
    fixes = [f"- {g['rule']} ({len(g['items'])}): {g['fix']}" for g in grouped(rep)][:12]
    return lines(
        head,
        f"Without the key: {rep['auth']}." if rep.get("auth") else "",
        table(rows, ["sev", "rule", "tool", "what"]) if rows else "No findings: every rule passed.",
        more(len(rows), len(findings), offset, "findings"),
        "How to fix:\n" + "\n".join(fixes) if fixes else "",
        f"Next: export_report with server '{rep['server']}' writes it as Markdown, HTML, JSON and a badge.")


class LintServer(Tool):
    name = "lint_server"
    title = "Lint and grade an MCP server"
    description = ("Lint a saved MCP server and grade it A-F: naming, descriptions, parameters, schemas, "
                   "annotations, duplicates, token cost, hidden instructions, and live probes (bad input on "
                   "read-only tools, a call without its key). Runs as a job; returns the grade, the findings and "
                   "how to fix each rule.")
    input_schema = obj({
        "server": string(SERVER),
        "probes": boolean("Also call its read-only tools with bad input and try it without its key.", default=True),
        "limit": integer("Most findings to list in the answer.", minimum=1, maximum=300, default=30),
    }, required=["server"])
    read_only = True
    open_world = True

    def __init__(self, doctor: Doctor, jobs: Jobs):
        self._d = doctor
        self._jobs = jobs

    def run(self, args: dict, ctx: Context) -> Any:
        name = self._d.server(args["server"])["name"]

        def work(jctx: Context) -> Result:
            rep = self._d.lint(name, jctx, probes=args["probes"])
            return Result(summary(rep, args["limit"]), data={"grade": rep["grade"], "score": rep["score"],
                                                              "counts": rep["counts"]})
        return self._jobs.run(ctx, "lint", f"Lint {name}", work, wait=20)


class ExportReport(Tool):
    name = "export_report"
    title = "Export a lint report"
    description = ("Write a server's latest lint report as Markdown, a standalone HTML page, JSON and an SVG grade "
                   "badge for a README. Returns the paths of the files written.")
    input_schema = obj({
        "server": string(SERVER),
        "folder": string("Folder to write into. Leave out for the work folder.", default=""),
    }, required=["server"])

    def __init__(self, doctor: Doctor):
        self._d = doctor

    def run(self, args: dict, ctx: Context) -> Any:
        folder = Path(args["folder"]).expanduser() if args["folder"] else None
        if folder is not None and folder.exists() and not folder.is_dir():
            raise ToolError(f"{folder} is a file, not a folder")
        name = self._d.server(args["server"])["name"]
        files = self._d.export(name, folder)
        rep = self._d.latest_report(name)
        return Result(f"Wrote the report of '{name}' (grade {rep['grade']}, {rep['score']}/100) as Markdown, HTML, "
                      f"JSON and a badge.", files=files)
