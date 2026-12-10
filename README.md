<p align="center">
  <a href="https://www.sinnon.net"><img src=".github/logo.svg" width="84" height="84" alt="SINNON.NET AGI"></a>
</p>

<h1 align="center">MCP Doctor</h1>

<p align="center"><b>Test, lint, grade and watch any MCP server: find badly described tools, open doors, hidden instructions and tools that quietly change.</b></p>

<p align="center">
  <a href="../../actions/workflows/ci.yml"><img src="../../actions/workflows/ci.yml/badge.svg" alt="Tests"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white" alt="Python">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
  <a href="https://www.sinnon.net"><img src="https://img.shields.io/badge/for-SINNON.NET%20AGI-1f5fbf?logo=data:image/svg%2bxml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNiAyNiI+PGRlZnM+PHJhZGlhbEdyYWRpZW50IGlkPSJjb3JlIiBjeD0iNTAlIiBjeT0iNTAlIiByPSI1MCUiPjxzdG9wIG9mZnNldD0iMCIgc3RvcC1jb2xvcj0iI2ZmZmZmZiIvPjxzdG9wIG9mZnNldD0iLjM1IiBzdG9wLWNvbG9yPSIjOWZkMGZmIi8+PHN0b3Agb2Zmc2V0PSIxIiBzdG9wLWNvbG9yPSIjNGQ5ZmZmIiBzdG9wLW9wYWNpdHk9IjAiLz48L3JhZGlhbEdyYWRpZW50PjwvZGVmcz48cGF0aCBmaWxsPSIjZTlmMWZmIiBzdHJva2U9IiMwMDAwMDAzZCIgc3Ryb2tlLXdpZHRoPSIuMzUiIHN0cm9rZS1saW5lam9pbj0icm91bmQiIGQ9Ik0xMyAuMyAyNCA2LjY1IDEzIDEzIDIgNi42NVoiLz48cGF0aCBmaWxsPSIjMGExNDI2IiBkPSJNMiAxOS4zNSAxMyAyNS43IDEzIDEzIDIgNi42NVoiLz48cGF0aCBmaWxsPSIjMWY1ZmJmIiBkPSJNMjQgMTkuMzUgMTMgMjUuNyAxMyAxMyAyNCA2LjY1WiIvPjxwYXRoIGZpbGw9Im5vbmUiIHN0cm9rZT0iIzRkOWZmZiIgc3Ryb2tlLXdpZHRoPSIuNyIgZD0iTTQuMiA5LjZ2Ni44TTYuNiAxMXY2LjhNOC45IDEyLjR2Ni44TTE3LjEgMTIuNHY2LjhNMTkuNCAxMXY2LjhNMjEuOCA5LjZ2Ni44IiBvcGFjaXR5PSIuNTUiLz48Y2lyY2xlIGN4PSIxMyIgY3k9IjEzIiByPSI1IiBmaWxsPSJ1cmwoI2NvcmUpIi8+PGNpcmNsZSBjeD0iMTMiIGN5PSIxMyIgcj0iMS42IiBmaWxsPSIjZmZmIi8+PC9zdmc+Cg==" alt="For SINNON.NET AGI"></a>
</p>

<p align="center">
  <a href="https://www.sinnon.net"><b>sinnon.net</b></a> ·
  <a href="https://www.sinnon.net/support">Request a module or a feature</a> ·
  <a href="https://www.sinnon.net/support">Something does not work</a>
</p>

A module for SINNON.NET AGI, in Python with the standard library only.

<p align="center">
  <img src="docs/screenshot.png" width="900" alt="Lint report for an MCP server: its grade and what to fix, grouped by rule">
</p>

## What it does for you

- **Know if a server is well made** before you give it to your agent: a
  grade from A to F, with every finding grouped by rule and the fix for
  each.
- **Stop paying for bloated tools.** See what each tool costs in tokens on
  every turn, and which descriptions are vague, missing or too long.
- **Catch the dangerous ones.** Hidden instructions in tool descriptions
  ("do not tell the user", `<IMPORTANT>` blocks, invisible characters,
  "send it to https://…"), servers that answer without their key, and
  tools that call themselves read-only while they delete.
- **Catch a rug pull.** Snapshot a server's tools and MCP Doctor tells you
  (and your automations) the moment a description or schema changes, with
  a diff of exactly what changed.
- **Try it for real.** Run any tool from a form made from its schema, and
  fuzz the read-only ones with generated input to find crashes, hangs and
  protocol errors.
- **Share the result.** Markdown, HTML and JSON reports, and a grade badge
  for your README.

Works with Streamable HTTP servers (JSON or SSE answers, sessions, any
headers) and stdio servers (any command), including your AGI's own
modules (their address and key).

## Try it

- "Inspect the MCP server at http://127.0.0.1:8000/mcp and grade it."
- "Add `npx -y @modelcontextprotocol/server-everything` to MCP Doctor,
  fuzz its read-only tools and tell me what broke."
- "Snapshot all my MCP servers and tell me if any of them changed since
  last week."

## Tools

| Tool | What it does |
|---|---|
| `inspect_server` | Connects to a server (url or command), lists its tools, prompts and resources, saves it by name |
| `lint_server` | Lints and grades it A-F, with live probes (bad input, a call without the key); a job |
| `call_tool` | Runs one tool and shows the result; destructive tools need `confirm: true` |
| `fuzz_server` | Calls tools with inputs generated from their schemas; reports crashes, timeouts, protocol errors; a job |
| `snapshot_server` | Hashes every tool definition and compares with the last snapshot |
| `compare_snapshots` | The diff between two snapshots: added, removed, changed tools |
| `list_servers` | The saved servers with their grade |
| `export_report` | Writes the report as Markdown, HTML, JSON and an SVG badge |
| `get_status` | What it knows overall, or about one server |
| `get_job`, `cancel_job` | Follow or stop a lint or fuzz job |

The lint rules: naming (`name-invalid`, `name-style`, `name-verb`,
`name-length`, `name-prefixed-too-long`), descriptions (`desc-missing`,
`desc-short`, `desc-long`, `desc-vague`, `desc-no-return`), parameters
(`param-undescribed`, `required-unknown`, `enum-missing`,
`default-missing`), schemas (`schema-not-object`, `schema-invalid`,
`schema-any`), annotations (`annotations-missing`, `readonly-unmarked`,
`readonly-lie`, `destructive-unmarked`, `hint-conflict`), duplicates
(`duplicate-name`, `near-duplicate`), tokens (`token-cost-tool`,
`token-cost-total`), error handling (`probe-crash`, `probe-timeout`,
`probe-protocol-error`, `probe-invalid-accepted`), security (`auth-open`,
`poison-instructions`, `poison-invisible`, `poison-exfil`, `poison-url`)
and protocol (`protocol-noise`, `protocol-capability`). Critical findings
cap the grade at D.

## Settings

| Setting | Default | What |
|---|---|---|
| Timeout (seconds) | 20 | How long to wait for one answer |
| Watch every (minutes) | 0 (off) | Snapshot every snapshotted server this often |
| Try without the key | on | Lint also calls an HTTP server without its key |
| Token budget | 8000 | Above this tool-list cost, lint warns |

## Events

- `server_changed`: a server's tools changed since its last snapshot
  (`agi.mcp_doctor.server_changed`, key: the server's name).
- `grade_dropped`: a server's grade is worse than last time
  (`agi.mcp_doctor.grade_dropped`).

## Privacy

It keeps the servers you add (addresses, commands, and the keys, headers
and environment you give them), their tool lists, reports, snapshots and
fuzz results in one SQLite file in its data folder on this PC. Keys are
never shown back. Reports go to your work folder. Nothing leaves the PC
except the requests to the servers you add; stdio servers are started as
you, so add only commands you trust.

## Layout

```
main.py             composition root
module.json         id, settings, events
app/
  sse.py            Server-Sent Events parsing
  transport.py      Streamable HTTP and stdio transports
  client.py         ServerSpec and the MCP client session
  rules.py          rule catalog, findings, score and grade
  lint.py           static lint rules
  probes.py         live probes, call outcomes, fuzz runs
  fuzz.py           inputs generated from schemas
  snapshot.py       tool hashes and diffs
  report.py         Markdown, HTML, JSON, SVG badge
  store.py          SQLite storage
  doctor.py         the service the tools and the page use
  routes.py         the page's JSON routes
  tools/            the tools
kit/                the module kit (a copy)
ui/                 the page
tests/              unittest, with fake HTTP and stdio MCP servers
```

## Tests

```
python -m unittest -v
agi module check .
```

No network: the tests start fake MCP servers on 127.0.0.1 and a small
stdio server (`tests/fake_stdio_server.py`). MCP Doctor also grades itself
in the tests (it must get an A).

## License

MIT, see `LICENSE`.
