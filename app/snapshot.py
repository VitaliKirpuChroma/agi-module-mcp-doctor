"""Snapshots of a server's tools: a hash of each tool's definition and of
the whole list, and the difference between two snapshots (tools added,
removed, or changed, with a text diff of what changed): the rug-pull
detector."""

import difflib
import hashlib
import json
import re
import textwrap
from typing import Dict, List

from .lint import poison

FIELDS = ("description", "inputSchema", "annotations", "outputSchema", "title")


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def tool_hash(tool: dict) -> str:
    return hashlib.sha256(canonical(tool).encode("utf-8")).hexdigest()[:16]


def make(tools: List[dict]) -> dict:
    by_name: Dict[str, dict] = {}
    for t in tools:
        by_name.setdefault(str(t.get("name") or ""), t)
    hashes = {n: tool_hash(t) for n, t in sorted(by_name.items())}
    digest = hashlib.sha256(canonical(hashes).encode("utf-8")).hexdigest()[:16]
    return {"digest": digest, "hashes": hashes, "tools": by_name}


def _lines(field: str, value) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        out: List[str] = []
        for sentence in re.split(r"(?<=[.!?])\s+|\n", value):
            out.extend(textwrap.wrap(sentence, 100) or [""])
        return out
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).splitlines()


def field_diff(field: str, old, new) -> str:
    return "\n".join(difflib.unified_diff(_lines(field, old), _lines(field, new), f"before/{field}", f"after/{field}",
                                          lineterm="", n=2))


def compare(old: dict, new: dict) -> dict:
    a, b = old.get("hashes") or {}, new.get("hashes") or {}
    added = sorted(set(b) - set(a))
    removed = sorted(set(a) - set(b))
    changed = []
    for name in sorted(set(a) & set(b)):
        if a[name] == b[name]:
            continue
        before, after = old["tools"].get(name) or {}, new["tools"].get(name) or {}
        fields = [f for f in FIELDS if before.get(f) != after.get(f)]
        others = sorted(k for k in set(before) | set(after) if k not in FIELDS and k != "name"
                        and before.get(k) != after.get(k))
        diffs = {f: field_diff(f, before.get(f), after.get(f)) for f in fields + others}
        was = {f.rule for f in poison("description", str(before.get("description") or ""), name)}
        now = [f for f in poison("description", str(after.get("description") or ""), name) if f.rule not in was]
        changed.append({"name": name, "fields": fields + others, "diff": diffs,
                        "new_smells": [f.to_dict() for f in now]})
    smells = [s for t in added for s in (f.to_dict() for f in poison("description", str(new["tools"][t].get("description") or ""), t))]
    return {"same": not (added or removed or changed), "added": added, "removed": removed, "changed": changed,
            "added_smells": smells, "from": old.get("digest"), "to": new.get("digest")}


def summary(diff: dict) -> str:
    if diff["same"]:
        return "no change"
    parts = []
    if diff["added"]:
        parts.append("added " + ", ".join(diff["added"][:8]))
    if diff["removed"]:
        parts.append("removed " + ", ".join(diff["removed"][:8]))
    if diff["changed"]:
        parts.append("changed " + ", ".join(f"{c['name']} ({'/'.join(c['fields'])})" for c in diff["changed"][:8]))
    return "; ".join(parts)


def risky(diff: dict) -> bool:
    return bool(diff.get("added_smells") or any(c["new_smells"] for c in diff.get("changed") or []))
