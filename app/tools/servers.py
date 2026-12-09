"""The tools that add and look at servers: inspect_server, list_servers and
get_status."""

from typing import Any

from kit import Context, Result, Tool, integer, mapping, obj, string
from kit.text import ago, clip, lines, more, table

from ..doctor import Doctor, kind_of
from ..lint import tokens

SERVER = "The saved server's name, as inspect_server or list_servers gave it, like 'weather'."


def tool_rows(tools, offset: int, limit: int):
    return [{"name": t.get("name"), "kind": kind_of(t), "tokens": tokens(t), "about": clip(t.get("description"), 80)}
            for t in tools[offset:offset + limit]]


class InspectServer(Tool):
    name = "inspect_server"
    title = "Inspect an MCP server"
    description = ("Connect to an MCP server (an HTTP url, or a stdio command to start) and list its tools, prompts "
                   "and resources; saves it under a name for the other tools. Use it first, also for the AGI's own "
                   "modules (url + key). Returns the server's info and a table of its tools with their kind and "
                   "token cost.")
    input_schema = obj({
        "url": string("Streamable HTTP address, like http://127.0.0.1:47401/mcp. Leave out for a stdio server.",
                      default=""),
        "command": string("Command that starts a stdio server, like 'npx -y @modelcontextprotocol/server-everything'. "
                          "Leave out for an HTTP server.", default=""),
        "name": string("Name to save it under, like 'weather'. Leave out to make one from the url or command.",
                       default=""),
        "key": string("Bearer key or token sent as 'Authorization: Bearer <key>' (an AGI module's key). Leave out "
                      "when none.", default=""),
        "headers": mapping("Extra HTTP headers to send, like {\"X-Api-Key\": \"...\"}. Leave out when none."),
        "cwd": string("Folder to start the stdio command in. Leave out for the module's folder.", default=""),
        "env": mapping("Extra environment variables for the stdio command, like {\"API_TOKEN\": \"...\"}. Leave out "
                       "when none."),
        "limit": integer("Most tools to list in the answer.", minimum=1, maximum=200, default=40),
        "offset": integer("Tools to skip, for paging.", minimum=0, default=0),
    })
    open_world = True

    def __init__(self, doctor: Doctor):
        self._d = doctor

    def run(self, args: dict, ctx: Context) -> Any:
        spec = self._d.spec(name=args["name"], url=args["url"], command=args["command"], key=args["key"],
                            headers=args.get("headers"), cwd=args["cwd"], env=args.get("env"))
        ctx.progress(0, None, f"connecting to {spec.target()}")
        server = self._d.inspect(spec)
        info = server["info"]
        si = info.get("serverInfo") or {}
        tools = server["tools"]
        total = sum(tokens(t) for t in tools)
        head = (f"Saved '{server['name']}' ({spec.kind}, {si.get('name', '?')} {si.get('version', '')}, protocol "
                f"{info.get('protocolVersion') or '?'}): {len(tools)} tools (about {total:,} tokens), "
                f"{len(server['prompts'])} prompts, {len(server['resources'])} resources.")
        notes = info.get("notes") or []
        rows = tool_rows(tools, args["offset"], args["limit"])
        return Result(lines(
            head,
            "Notes: " + "; ".join(notes[:5]) if notes else "",
            table(rows, [("name", "tool"), "kind", "tokens", "about"]) if rows else "It lists no tools.",
            more(len(rows), len(tools), args["offset"], "tools"),
            f"Next: lint_server with server '{server['name']}' grades it; snapshot_server records its tools to "
            f"catch later changes."), data={"server": server["name"], "tools": len(tools), "tokens": total})


class ListServers(Tool):
    name = "list_servers"
    title = "List saved servers"
    description = ("List the MCP servers saved with inspect_server, with their kind, address, tool count, last "
                   "grade and snapshot count. Returns a table; use the names with the other tools.")
    input_schema = obj({
        "limit": integer("Most servers to list.", minimum=1, maximum=200, default=50),
        "offset": integer("Servers to skip, for paging.", minimum=0, default=0),
    })
    read_only = True

    def __init__(self, doctor: Doctor):
        self._d = doctor

    def run(self, args: dict, ctx: Context) -> Any:
        servers = self._d.store.servers()
        if not servers:
            return "No servers saved yet. Call inspect_server with a url (HTTP) or a command (stdio) to add one."
        page = servers[args["offset"]:args["offset"] + args["limit"]]
        rows = [{"name": s["name"], "kind": s["spec"].kind, "target": clip(s["spec"].target(), 60),
                 "tools": len(s["tools"]), "grade": f"{s['grade']} ({s['score']})" if s["grade"] else "not linted",
                 "snapshots": s["snapshots"], "checked": ago(s["checked"]) if s["checked"] else ""} for s in page]
        return Result(lines(f"{len(servers)} saved server(s).",
                            table(rows, ["name", "kind", "target", "tools", "grade", "snapshots", "checked"]),
                            more(len(page), len(servers), args["offset"], "servers")),
                      data=[{k: v for k, v in r.items()} for r in rows])


class GetStatus(Tool):
    name = "get_status"
    title = "MCP Doctor status"
    description = ("Show what MCP Doctor knows: saved servers and their grades, watching, and running jobs; with a "
                   "server, its last lint, snapshots and fuzz run. Returns a short summary with the next step.")
    input_schema = obj({"server": string(SERVER + " Leave out for the overall status.", default="")})
    read_only = True

    def __init__(self, doctor: Doctor, jobs):
        self._d = doctor
        self._jobs = jobs

    def run(self, args: dict, ctx: Context) -> Any:
        if args["server"]:
            return self._one(args["server"])
        st = self._d.status()
        running = self._jobs.running() if self._jobs else []
        watch = (f"Watching {len(st['watched'])} server(s) every {st['watch_minutes']:g} min" +
                 (f", last {ago(st['last_watch'])}." if st["last_watch"] else ".")) if st["watch_minutes"] else \
            "Watching is off (setting watch_minutes)."
        grades = ", ".join(f"{n} {g}" for n, g in st["grades"].items()) or "none yet"
        return Result(lines(
            f"{st['servers']} saved server(s); grades: {grades}.",
            watch,
            f"{len(st['watched'])} server(s) have snapshots: {', '.join(st['watched']) or 'none'}.",
            f"Running jobs: {', '.join(f'{j.id} {j.title}' for j in running)}." if running else "No jobs running.",
            "Next: inspect_server to add a server." if not st["servers"] else ""), data=st)

    def _one(self, name: str) -> Result:
        s = self._d.server(name)
        reps = self._d.store.grades(s["name"], 5)
        snaps = self._d.store.snapshots(s["name"], 3)
        fz = self._d.store.last_fuzz(s["name"])
        trend = " → ".join(f"{r['grade']}" for r in reversed(reps)) or "never linted"
        out = [f"'{s['name']}' ({s['spec'].kind}, {s['spec'].target()}): {len(s['tools'])} tools.",
               f"Grades, oldest first: {trend}" + (f" (last {ago(reps[0]['created'])})." if reps else ".")]
        if snaps:
            out.append(f"Last snapshot #{snaps[0]['id']} {ago(snaps[0]['created'])}: {snaps[0]['change']}.")
        else:
            out.append("No snapshots: snapshot_server records its tools.")
        if fz:
            bad = len(fz.get("problems") or [])
            out.append(f"Last fuzz {ago(fz['created'])}: {fz.get('calls', 0)} calls, {bad} problem(s).")
        notes = s["info"].get("notes") or []
        if notes:
            out.append("Protocol notes: " + "; ".join(notes[:4]))
        if s["info"].get("stderr"):
            out.append("Its stderr (last lines): " + " | ".join(s["info"]["stderr"][-3:]))
        return Result("\n".join(out), data={"server": s["name"], "grades": reps, "snapshots": snaps})
