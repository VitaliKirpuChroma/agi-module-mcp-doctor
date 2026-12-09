"""The tools that run a server's tools: call_tool (one call, with a
confirmation for destructive ones) and fuzz_server (generated inputs)."""

import json
from typing import Any

from kit import Context, Jobs, Result, Tool, array, boolean, integer, mapping, obj, string
from kit.text import clip, lines, table

from ..doctor import Doctor
from ..probes import result_text
from .servers import SERVER

OUTCOME = {"ok": "ok", "tool_error": "a tool error (isError)", "rejected": "rejected as invalid params (-32602)",
           "protocol_error": "a protocol error", "timeout": "a timeout", "crash": "a crash"}


class CallTool(Tool):
    name = "call_tool"
    title = "Call a tool on a server"
    description = ("Run one tool of a saved MCP server with arguments and show its result. Says first whether the "
                   "tool is read-only; destructive or unmarked tools run only with confirm: true, after the person "
                   "agreed. Returns how it ended, the time taken and the result's text and structured content.")
    input_schema = obj({
        "server": string(SERVER),
        "tool": string("The tool's name on that server, like 'get_weather'."),
        "arguments": mapping("The tool's arguments as an object, like {\"city\": \"Oslo\"}. Leave out for none."),
        "confirm": boolean("true to run a destructive or unmarked tool, once the person agreed.", default=False),
    }, required=["server", "tool"])
    open_world = True

    def __init__(self, doctor: Doctor):
        self._d = doctor

    def run(self, args: dict, ctx: Context) -> Any:
        definition, kind, out = self._d.call(args["server"], args["tool"], args.get("arguments") or {},
                                             args["confirm"])
        result = out.result or {}
        text = result_text(result, 6000)
        structured = result.get("structuredContent")
        return Result(lines(
            f"{args['tool']} is {kind}. Ran it in {out.ms} ms: {OUTCOME.get(out.kind, out.kind)}.",
            out.detail if out.kind not in ("ok", "tool_error") else "",
            f"Result: {text}" if text else ("" if out.kind not in ("ok", "tool_error") else "Result: (no text)"),
            "Structured: " + clip(json.dumps(structured, ensure_ascii=False), 3000) if structured is not None else ""),
            data={"outcome": out.kind, "ms": out.ms, "kind": kind, "result": result or None},
            is_error=out.kind in ("timeout", "crash", "protocol_error"))


class FuzzServer(Tool):
    name = "fuzz_server"
    title = "Fuzz a server's tools"
    description = ("Fuzz a saved MCP server: call its read-only tools with inputs generated from their schemas "
                   "(valid, missing, wrong-typed, empty, huge, odd Unicode, injection, out of range). Changing "
                   "tools only with include_changing. Runs as a job; returns per-tool counts and every crash, "
                   "timeout and protocol error with the input that caused it.")
    input_schema = obj({
        "server": string(SERVER),
        "rounds": integer("Inputs per tool.", minimum=1, maximum=50, default=10),
        "include_changing": boolean("Also fuzz tools not marked read-only (they may change or delete data).",
                                    default=False),
        "tools": array("Only these tools, by name. Leave out for all that qualify.", string("A tool name.")),
    }, required=["server"])
    open_world = True

    def __init__(self, doctor: Doctor, jobs: Jobs):
        self._d = doctor
        self._jobs = jobs

    def run(self, args: dict, ctx: Context) -> Any:
        name = self._d.server(args["server"])["name"]

        def work(jctx: Context) -> Result:
            res = self._d.fuzz(name, jctx, args["rounds"], args["include_changing"], args.get("tools") or None)
            return Result(render(res), data={"calls": res["calls"], "problems": len(res["problems"])})
        return self._jobs.run(ctx, "fuzz", f"Fuzz {name}", work, wait=20)


def render(res: dict) -> str:
    rows = [{"tool": r["tool"], "calls": r["calls"], "ok": r["ok"], "tool err": r["tool_error"],
             "rejected": r["rejected"], "protocol": r["protocol_error"], "timeouts": r["timeout"],
             "crashes": r["crash"], "slowest ms": r["slowest_ms"]} for r in res["tools"]]
    probs = [{"tool": p["tool"], "case": p["case"], "kind": p["kind"], "detail": clip(p["detail"], 90),
              "input": clip(p["args"], 70)} for p in res["problems"][:25]]
    bad = len(res["problems"])
    head = (f"Fuzzed '{res['server']}': {res['calls']} calls on {len(rows)} tool(s), "
            + (f"{bad} problem(s)." if bad else "no crashes, timeouts or protocol errors."))
    return lines(
        head,
        table(rows, ["tool", "calls", "ok", "tool err", "rejected", "protocol", "timeouts", "crashes", "slowest ms"])
        if rows else "No tool qualified (none is marked read-only): pass include_changing: true to fuzz them all.",
        "Problems:\n" + table(probs, ["tool", "case", "kind", "detail", "input"]) if probs else "",
        f"Skipped (not read-only): {', '.join(res['skipped'][:15])}." if res["skipped"] else "",
        f"The server was restarted {res['restarts']} time(s) after crashing or hanging." if res.get("restarts") else "")
