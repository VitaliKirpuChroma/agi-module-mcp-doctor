"""Reports a person keeps or shares: the lint report as Markdown, a
standalone HTML page and JSON, and an SVG grade badge for a README."""

import datetime
import html
import json
from typing import Dict, List

from .rules import RULES, by_rule

COLORS = {"A": "#2da44e", "B": "#6f9e2b", "C": "#c69026", "D": "#e36209", "F": "#cf222e", "": "#6e7781"}
SEV_MARK = {"critical": "CRITICAL", "error": "error", "warning": "warning", "info": "info"}


def _width(text: str) -> int:
    return int(sum(7.2 if c.isupper() or c.isdigit() else 6.2 for c in text) + 12)


def badge(grade: str, score=None, label: str = "MCP grade") -> str:
    value = grade + (f" {score}" if score is not None and grade else "") if grade else "none"
    lw, rw = _width(label), _width(value)
    color = COLORS.get(grade, COLORS[""])
    e = html.escape
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{lw + rw}" height="20" role="img" '
            f'aria-label="{e(label)}: {e(value)}"><title>{e(label)}: {e(value)}</title>'
            f'<linearGradient id="s" x2="0" y2="100%"><stop offset="0" stop-color="#bbb" stop-opacity=".1"/>'
            f'<stop offset="1" stop-opacity=".1"/></linearGradient>'
            f'<clipPath id="r"><rect width="{lw + rw}" height="20" rx="3" fill="#fff"/></clipPath>'
            f'<g clip-path="url(#r)"><rect width="{lw}" height="20" fill="#555"/>'
            f'<rect x="{lw}" width="{rw}" height="20" fill="{color}"/>'
            f'<rect width="{lw + rw}" height="20" fill="url(#s)"/></g>'
            f'<g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11">'
            f'<text x="{lw / 2}" y="14">{e(label)}</text>'
            f'<text x="{lw + rw / 2}" y="14" font-weight="bold">{e(value)}</text></g></svg>')


def _date(ts) -> str:
    return datetime.datetime.fromtimestamp(ts or 0).strftime("%Y-%m-%d %H:%M")


def data(server: dict, report: dict) -> dict:
    spec = server["spec"]
    return {"server": server["name"], "target": spec.target(), "kind": spec.kind,
            "serverInfo": server.get("info", {}).get("serverInfo", {}), "created": report.get("created"),
            "score": report.get("score"), "grade": report.get("grade"), "counts": report.get("counts", {}),
            "stats": report.get("stats", {}), "auth": report.get("auth", ""), "findings": report.get("findings", []),
            "probes": report.get("probes", []), "rules": {k: {"severity": r.severity, "title": r.title, "fix": r.fix}
                                                         for k, r in RULES.items()}}


def markdown(server: dict, report: dict) -> str:
    d = data(server, report)
    stats = d["stats"]
    c = d["counts"]
    out: List[str] = [
        f"# MCP Doctor report: {d['server']}", "",
        f"**Grade {d['grade']}** ({d['score']}/100) · {stats.get('tools', 0)} tools · about "
        f"{stats.get('tokens', 0):,} tokens · {_date(d['created'])}", "",
        f"- Server: `{d['target']}` ({d['kind']})",
        f"- Findings: {c.get('critical', 0)} critical, {c.get('error', 0)} errors, {c.get('warning', 0)} warnings, "
        f"{c.get('info', 0)} info",
    ]
    if d["auth"]:
        out.append(f"- Without the key: {d['auth']}")
    out.append("")
    groups = by_rule(d["findings"])
    if not groups:
        out += ["No findings. Well made.", ""]
    for g in groups:
        out += [f"## {SEV_MARK[g['severity']]}: {g['title']} (`{g['rule']}`, {len(g['items'])})", "",
                f"Fix: {g['fix']}", ""]
        for f in g["items"][:50]:
            out.append(f"- `{f['tool']}`: {f['message']}")
        out.append("")
    per_tool: Dict[str, int] = stats.get("per_tool") or {}
    if per_tool:
        out += ["## Token cost per tool", "", "| Tool | Tokens |", "|---|---:|"]
        for name, cost in sorted(per_tool.items(), key=lambda x: -x[1]):
            out.append(f"| `{name}` | {cost:,} |")
        out.append("")
    out.append("Made by MCP Doctor for SINNON.NET AGI.")
    return "\n".join(out) + "\n"


CSS = """body{font:14px/1.5 system-ui,Segoe UI,sans-serif;margin:0;background:#f6f7f9;color:#1f2328}
main{max-width:960px;margin:0 auto;padding:24px}header{display:flex;gap:20px;align-items:center}
.g{width:88px;height:88px;border-radius:14px;color:#fff;display:grid;place-items:center;font:700 44px system-ui}
h1{margin:0;font-size:22px}.m{color:#59636e}section{background:#fff;border:1px solid #dde1e6;border-radius:8px;
padding:14px 16px;margin-top:14px}h2{font-size:15px;margin:0 0 6px}.b{display:inline-block;padding:1px 8px;
border-radius:10px;font-size:11px;font-weight:600;color:#fff;margin-right:6px}.critical{background:#8250df}
.error{background:#cf222e}.warning{background:#bf8700}.info{background:#0969da}ul{margin:6px 0 0;padding-left:18px}
code{font:12px Consolas,monospace;background:#eef0f3;padding:1px 4px;border-radius:4px}table{border-collapse:collapse}
td,th{padding:3px 10px;border-bottom:1px solid #eee;text-align:left}"""


def page(server: dict, report: dict) -> str:
    d = data(server, report)
    e = html.escape
    stats = d["stats"]
    color = COLORS.get(d["grade"] or "", COLORS[""])
    parts = [f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>MCP Doctor: {e(d['server'])}"
             f"</title><style>{CSS}</style></head><body><main><header>"
             f"<div class=\"g\" style=\"background:{color}\">{e(d['grade'] or '?')}</div><div>"
             f"<h1>{e(d['server'])}</h1><div class=\"m\">{e(d['target'])} · score {d['score']}/100 · "
             f"{stats.get('tools', 0)} tools · about {stats.get('tokens', 0):,} tokens · {_date(d['created'])}</div>"]
    if d["auth"]:
        parts.append(f"<div class=\"m\">Without the key: {e(d['auth'])}</div>")
    parts.append("</div></header>")
    groups = by_rule(d["findings"])
    if not groups:
        parts.append("<section><h2>No findings</h2>Every rule passed.</section>")
    for g in groups:
        parts.append(f"<section><h2><span class=\"b {g['severity']}\">{g['severity']}</span>{e(g['title'])} "
                     f"<code>{e(g['rule'])}</code> × {len(g['items'])}</h2><div class=\"m\">Fix: {e(g['fix'])}</div><ul>")
        parts += [f"<li><code>{e(f['tool'])}</code> {e(f['message'])}</li>" for f in g["items"][:80]]
        parts.append("</ul></section>")
    per_tool = stats.get("per_tool") or {}
    if per_tool:
        parts.append("<section><h2>Token cost per tool</h2><table><tr><th>Tool</th><th>Tokens</th></tr>")
        parts += [f"<tr><td><code>{e(n)}</code></td><td>{c:,}</td></tr>"
                  for n, c in sorted(per_tool.items(), key=lambda x: -x[1])]
        parts.append("</table></section>")
    parts.append("<p class=\"m\">Made by MCP Doctor for SINNON.NET AGI.</p></main></body></html>")
    return "".join(parts)


def as_json(server: dict, report: dict) -> str:
    return json.dumps(data(server, report), ensure_ascii=False, indent=2)
