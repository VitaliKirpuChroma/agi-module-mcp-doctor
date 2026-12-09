"""The rug-pull tools: snapshot_server records a server's tools, and
compare_snapshots shows what changed between two snapshots."""

from typing import Any

from kit import Context, Result, Tool, integer, obj, string
from kit.text import ago, lines

from ..doctor import Doctor
from .servers import SERVER


def render_diff(diff: dict, limit: int = 6000) -> str:
    if diff["same"]:
        return "No change: every tool definition is the same."
    out = []
    if diff["added"]:
        out.append("Added: " + ", ".join(diff["added"]))
    if diff["removed"]:
        out.append("Removed: " + ", ".join(diff["removed"]))
    for c in diff["changed"]:
        out.append(f"Changed {c['name']} ({', '.join(c['fields'])}):")
        for field, text in c["diff"].items():
            out.append(text)
        for s in c["new_smells"]:
            out.append(f"  NEW SMELL {s['rule']}: {s['message']}")
    for s in diff.get("added_smells") or []:
        out.append(f"NEW TOOL SMELL {s['rule']} in {s['tool']}: {s['message']}")
    text = "\n".join(out)
    return text if len(text) <= limit else text[:limit - 1] + "…"


class SnapshotServer(Tool):
    name = "snapshot_server"
    title = "Snapshot a server's tools"
    description = ("Record a hash of every tool definition of a saved MCP server and compare it with its last "
                   "snapshot, to catch tools that quietly changed (a rug pull). Tells the AGI (server_changed) on a "
                   "change. Returns the snapshot id and what was added, removed or changed, with a text diff.")
    input_schema = obj({"server": string(SERVER)}, required=["server"])
    open_world = True

    def __init__(self, doctor: Doctor):
        self._d = doctor

    def run(self, args: dict, ctx: Context) -> Any:
        snap, diff = self._d.snapshot(args["server"])
        name = self._d.server(args["server"])["name"]
        head = f"Snapshot #{snap['id']} of '{name}': {len(snap['hashes'])} tools, digest {snap['digest']}."
        if diff is None:
            body = "It is the first one: snapshot it again later (or turn on watch_minutes) to catch changes."
        else:
            body = render_diff(diff)
        return Result(lines(head, body), data={"id": snap["id"], "digest": snap["digest"],
                                               "changed": bool(diff and not diff["same"])})


class CompareSnapshots(Tool):
    name = "compare_snapshots"
    title = "Compare two snapshots"
    description = ("Compare two snapshots of a saved MCP server: tools added, removed and changed, with a unified "
                   "diff of each changed description and schema and any new hidden-instruction smell. Without ids "
                   "it compares the last two. Returns the diff as text.")
    input_schema = obj({
        "server": string(SERVER),
        "from_id": integer("The older snapshot's id. Leave out for the one before to_id.", minimum=0, default=0),
        "to_id": integer("The newer snapshot's id. Leave out for the latest.", minimum=0, default=0),
    }, required=["server"])
    read_only = True

    def __init__(self, doctor: Doctor):
        self._d = doctor

    def run(self, args: dict, ctx: Context) -> Any:
        old, new, diff = self._d.compare(args["server"], args["from_id"] or None, args["to_id"] or None)
        head = (f"Snapshot #{old['id']} ({ago(old['created'])}, {len(old['hashes'])} tools) → #{new['id']} "
                f"({ago(new['created'])}, {len(new['hashes'])} tools):")
        return Result(lines(head, render_diff(diff)),
                      data={"from": old["id"], "to": new["id"], "same": diff["same"], "added": diff["added"],
                            "removed": diff["removed"], "changed": [c["name"] for c in diff["changed"]]})
