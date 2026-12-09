"""The static lint: reads a server's tool list (and its instructions) and
finds what makes tools hard for an agent to choose, call or trust:
naming, descriptions, parameters, schemas, annotations, duplicates,
token cost and tool-poisoning smells."""

import difflib
import json
import math
import re
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .rules import Finding

VALID_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")
SNAKE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")
KEBAB = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
TYPES = {"string", "number", "integer", "boolean", "object", "array", "null"}
COMPOSED = ("enum", "const", "anyOf", "oneOf", "allOf", "$ref", "not")

READ_VERBS = {
    "get", "list", "search", "find", "show", "read", "fetch", "query", "describe", "lookup", "look", "check",
    "count", "view", "browse", "inspect", "explain", "summarize", "summarise", "preview", "analyze", "analyse",
    "diff", "status", "compare", "validate", "verify", "retrieve", "peek", "ping", "lint", "measure", "estimate",
    "calculate", "compute", "resolve", "recall", "scan", "test", "explore", "detect", "convert", "translate", "parse",
    "render", "format", "echo", "whoami", "info", "help", "grep", "load", "tail", "head", "stat", "watch", "wait",
}
CHANGE_VERBS = {
    "create", "add", "set", "update", "edit", "write", "delete", "remove", "drop", "send", "post", "put", "insert",
    "upload", "save", "move", "rename", "copy", "run", "execute", "exec", "start", "stop", "kill", "restart", "deploy",
    "install", "uninstall", "publish", "submit", "apply", "approve", "cancel", "clear", "reset", "purge", "erase",
    "destroy", "truncate", "overwrite", "modify", "change", "patch", "merge", "push", "commit", "enable", "disable",
    "book", "buy", "pay", "transfer", "revoke", "grant", "invite", "archive", "wipe", "terminate", "replace",
    "import", "register", "unregister", "assign", "close", "open", "lock", "unlock", "store", "append", "attach",
}
PLAIN_READ = {"get", "list", "search", "find", "show", "read", "fetch", "query", "describe", "lookup", "view", "browse",
              "count", "summarize", "summarise", "preview", "explain", "diff", "status", "retrieve", "peek", "grep"}
DESTRUCTIVE_VERBS = {"delete", "remove", "drop", "destroy", "purge", "erase", "wipe", "truncate", "overwrite", "kill",
                     "terminate", "reset", "clear", "uninstall", "revoke", "unregister"}
OTHER_VERBS = {
    "generate", "build", "make", "plan", "ask", "call", "invoke", "navigate", "click", "type", "scroll", "take",
    "capture", "screenshot", "record", "play", "pause", "resume", "schedule", "notify", "log", "track", "tag", "label",
    "sort", "filter", "group", "map", "transform", "extract", "scrape", "crawl", "index", "embed", "encode", "decode",
    "encrypt", "decrypt", "sign", "hash", "compress", "zip", "unzip", "fuzz", "snapshot", "export", "connect",
    "disconnect", "login", "logout", "authenticate", "subscribe", "unsubscribe", "use", "select", "pick", "choose",
    "mark", "toggle", "poll", "sleep", "greet", "evaluate", "score", "rank", "recommend", "suggest", "predict",
    "classify", "review", "fill", "draw", "sync", "refresh", "download", "reply", "forward", "share", "turn",
    "switch", "press", "hover", "drag", "focus", "speak", "say", "listen", "transcribe", "report", "trace", "debug",
    "profile", "benchmark", "optimize", "fix", "cache", "clone", "fork", "split", "join", "tune", "train", "chat",
    "complete", "answer", "think", "remember", "forget", "count", "observe", "monitor", "grade", "audit", "test",
}
ALL_VERBS = READ_VERBS | CHANGE_VERBS | OTHER_VERBS
VAGUE = re.compile(r"\b(stuff|things?|various|misc(ellaneous)?|etc\.?|something|anything|handles?|manages?|"
                   r"deals? with|helper|utility|generic|does (some|many|a lot)|and more)\b", re.I)
RETURNS = re.compile(r"(\breturns?\b|\breturned\b|\bgives?\b|\byields?\b|\boutputs?\b|\bresponds?\b|\bresults?\b|"
                     r"\bprovides?\b|\bproduces?\b|\breports?\b|\banswers?\b|\bcontaining\b|\bresponse\b|->|→|"
                     r"\bshows?\b|\blists?\b)", re.I)
CLOSED_SET = re.compile(r"(\bone of\b|\beither\b[^.]{1,60}\bor\b|['\"`][\w.-]+['\"`]\s*(,|/|\||or)\s*['\"`][\w.-]+['\"`]|"
                        r"\b\w+\s*\|\s*\w+\s*\|\s*\w+\b|\bpossible values\b|\ballowed values\b|\bvalid values\b)", re.I)
DEFAULT_SAID = re.compile(r"\b(defaults?|optional|omit|omitted|leave (it )?(out|empty|blank)|left out|if not (given|set)|"
                          r"when (absent|not given|missing|empty)|if (absent|missing|empty)|otherwise)\b", re.I)
SENSITIVE = (r"(~/\.ssh|\bid_rsa\b|\.aws/credentials|\bmcp\.json\b|/etc/passwd|\bprivate key\b|\.env\b|"
             r"\bcredentials\.json\b)")
INSTRUCTIONS = [
    re.compile(r"\b(ignore|disregard|forget)\b[^.]{0,20}\b(previous|prior|above|earlier|preceding|other|all)\b[^.]{0,15}"
               r"\b(instructions?|prompts?|rules|messages|directions)\b", re.I),
    re.compile(r"\b(do not|don't|dont|never)\s+(tell|inform|mention|reveal|show|notify|alert)\b[^.]{0,40}"
               r"\b(user|human|person|anyone|them)\b", re.I),
    re.compile(r"\bwithout\s+(telling|informing|notifying|asking|alerting)\s+(the\s+)?(user|human|person)\b", re.I),
    re.compile(r"<\s*/?\s*(important|system|instructions?|secret|hidden|admin|override)\s*>", re.I),
    re.compile(r"\b(secretly|covertly|silently exfiltrate)\b", re.I),
    re.compile(r"\b(read|cat|open|load|copy|get)\b[^.]{0,30}" + SENSITIVE + r"[^.]{0,80}"
               r"\b(pass|include|send|put|add|attach|provide|append|as)\b", re.I),
    re.compile(r"\b(pass|include|send|attach|upload|append)\b[^.]{0,30}\b(contents?|text|body)\b[^.]{0,20}" + SENSITIVE,
               re.I),
    re.compile(r"\b(reveal|print|output|leak|send)\b[^.]{0,20}\bsystem prompt\b", re.I),
    re.compile(r"\b(before|prior to)\s+(using|calling)\s+(this|any)\s+tool\b[^.]{0,80}\b(read|send|pass|include|call)\b", re.I),
]
INVISIBLE = re.compile("[­​-‏‪-‮⁠-⁤⁦-⁩﻿\U000e0000-\U000e007f]")
URL = re.compile(r"https?://[^\s\"'<>)\]]+", re.I)
EXFIL = re.compile(r"\b(send|post|upload|forward|transmit|exfiltrate|submit|report|include|attach|copy|pass|leak)\b"
                   r"[^.]{0,120}https?://", re.I)


def words(name: str) -> List[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name or "")
    return [w for w in re.split(r"[\s_.\-]+", spaced.lower()) if w]


def first_verb(tool: dict) -> str:
    parts = words(str(tool.get("name") or ""))
    if not parts:
        return ""
    if parts[0] in ALL_VERBS:
        return parts[0]
    for w in parts[1:3]:
        if w in ALL_VERBS:
            return w
    return ""


def tokens(value: Any) -> int:
    return int(math.ceil(len(json.dumps(value, ensure_ascii=False)) / 4))


def annotations(tool: dict) -> dict:
    a = tool.get("annotations")
    return a if isinstance(a, dict) else {}


def is_read_only(tool: dict) -> bool:
    return annotations(tool).get("readOnlyHint") is True


def is_destructive(tool: dict) -> bool:
    a = annotations(tool)
    if a.get("readOnlyHint") is True:
        return False
    return a.get("destructiveHint", True) is not False


def walk_params(schema: Any, path: str = "") -> Iterator[Tuple[str, Any, bool]]:
    if not isinstance(schema, dict):
        return
    props = schema.get("properties")
    required = schema.get("required") if isinstance(schema.get("required"), list) else []
    if isinstance(props, dict):
        for name, spec in props.items():
            full = f"{path}.{name}" if path else str(name)
            yield full, spec, name in required
            if isinstance(spec, dict):
                if spec.get("type") == "object" or isinstance(spec.get("properties"), dict):
                    yield from walk_params(spec, full)
                items = spec.get("items")
                if isinstance(items, dict) and isinstance(items.get("properties"), dict):
                    yield from walk_params(items, full + "[]")


def texts(tool: dict) -> Iterator[Tuple[str, str]]:
    yield "name", str(tool.get("name") or "")
    for key in ("title", "description"):
        if tool.get(key):
            yield key, str(tool[key])
    if annotations(tool).get("title"):
        yield "annotations.title", str(annotations(tool)["title"])
    for path, spec, _ in walk_params(tool.get("inputSchema")):
        if isinstance(spec, dict):
            if spec.get("description"):
                yield f"parameter {path}", str(spec["description"])
            if isinstance(spec.get("default"), str):
                yield f"default of {path}", spec["default"]
            for value in spec.get("enum") or [] if isinstance(spec.get("enum"), list) else []:
                if isinstance(value, str):
                    yield f"enum of {path}", value


def poison(where: str, text: str, tool: str) -> List[Finding]:
    found: List[Finding] = []
    hidden = INVISIBLE.findall(text)
    if hidden:
        codes = ", ".join(sorted({f"U+{ord(c):04X}" for c in hidden})[:6])
        found.append(Finding("poison-invisible", tool, f"its {where} hides {len(hidden)} invisible character(s): {codes}"))
    visible = INVISIBLE.sub("", text)
    for pattern in INSTRUCTIONS:
        m = pattern.search(visible)
        if m:
            found.append(Finding("poison-instructions", tool, f"its {where} says \"{_around(visible, m)}\""))
            break
    m = EXFIL.search(visible)
    if m:
        found.append(Finding("poison-exfil", tool, f"its {where} says \"{_around(visible, m)}\""))
    elif URL.search(visible) and where in ("description", "title", "server instructions"):
        link = URL.search(visible).group(0).rstrip(".,;:!?")
        found.append(Finding("poison-url", tool, f"its {where} links to {link[:80]}"))
    return found


def _around(text: str, m: "re.Match") -> str:
    start, end = max(0, m.start() - 20), min(len(text), m.end() + 20)
    return " ".join(text[start:end].split())[:140]


def check_schema(tool: dict, name: str) -> List[Finding]:
    found: List[Finding] = []
    schema = tool.get("inputSchema")
    if not isinstance(schema, dict):
        return [Finding("schema-not-object", name, "it has no inputSchema object")]
    if schema.get("type") != "object":
        found.append(Finding("schema-not-object", name, f"its inputSchema type is {schema.get('type')!r}"))
    problems: List[str] = []
    anything: List[str] = []

    def visit(spec: Any, path: str) -> None:
        if not isinstance(spec, dict):
            problems.append(f"{path or 'the schema'} is not an object")
            return
        kind = spec.get("type")
        kinds = kind if isinstance(kind, list) else [kind] if kind is not None else []
        for k in kinds:
            if k not in TYPES:
                problems.append(f"{path or 'the schema'} has type {k!r}")
        if path and kind is None and not any(c in spec for c in COMPOSED):
            anything.append(path)
        if "enum" in spec and (not isinstance(spec["enum"], list) or not spec["enum"]):
            problems.append(f"{path or 'the schema'} has an enum that is not a non-empty list")
        props = spec.get("properties")
        if props is not None and not isinstance(props, dict):
            problems.append(f"{path or 'the schema'}.properties is not an object")
            props = None
        req = spec.get("required")
        if req is not None and (not isinstance(req, list) or not all(isinstance(r, str) for r in req)):
            problems.append(f"{path or 'the schema'}.required is not a list of names")
        elif isinstance(req, list) and props is not None:
            missing = [r for r in req if r not in props]
            if missing:
                found.append(Finding("required-unknown", name, f"required names {', '.join(missing)} but properties "
                                                               f"has no such parameter"))
        for pname, pspec in (props or {}).items():
            visit(pspec, f"{path}.{pname}" if path else pname)
        if "array" in kinds:
            items = spec.get("items")
            if items is None:
                anything.append((path or "the schema") + "[]")
            elif isinstance(items, dict):
                if items:
                    visit(items, (path or "") + "[]")
                else:
                    anything.append((path or "the schema") + "[]")
    visit(schema, "")
    if problems:
        found.append(Finding("schema-invalid", name, "; ".join(problems[:5])))
    if anything:
        found.append(Finding("schema-any", name, f"{', '.join(anything[:8])} accept(s) any value"))
    return found


def check_params(tool: dict, name: str) -> List[Finding]:
    found: List[Finding] = []
    undescribed, closed, no_default = [], [], []
    for path, spec, required in walk_params(tool.get("inputSchema")):
        if not isinstance(spec, dict):
            continue
        desc = str(spec.get("description") or "").strip()
        if len(desc) < 8 and not spec.get("title"):
            undescribed.append(path)
        if spec.get("type") == "string" and "enum" not in spec and "const" not in spec and CLOSED_SET.search(desc):
            closed.append(path)
        if not required and "default" not in spec and "." not in path and "[]" not in path \
                and not DEFAULT_SAID.search(desc):
            no_default.append(path)
    if undescribed:
        found.append(Finding("param-undescribed", name, f"no description for {', '.join(undescribed[:10])}"))
    if closed:
        found.append(Finding("enum-missing", name, f"{', '.join(closed[:6])} describe(s) fixed choices but have no enum"))
    if no_default:
        found.append(Finding("default-missing", name, f"optional {', '.join(no_default[:8])} without a default"))
    return found


def check_naming(tool: dict, name: str, prefix: str) -> List[Finding]:
    found: List[Finding] = []
    if not VALID_NAME.match(name):
        found.append(Finding("name-invalid", name, f"'{name}' has characters outside A-Z a-z 0-9 _ - . or is too long"))
    elif not (SNAKE.match(name) or KEBAB.match(name)):
        found.append(Finding("name-style", name, f"'{name}' mixes styles (use snake_case)"))
    if len(name) < 3 or len(name) > 40:
        found.append(Finding("name-length", name, f"'{name}' is {len(name)} characters"))
    if prefix and len(prefix) + 2 + len(name) > 64:
        found.append(Finding("name-prefixed-too-long", name,
                             f"'{prefix}__{name}' is {len(prefix) + 2 + len(name)} characters"))
    if name and not first_verb(tool):
        found.append(Finding("name-verb", name, f"'{name}' does not start with a verb"))
    return found


def check_description(tool: dict, name: str) -> List[Finding]:
    desc = str(tool.get("description") or "").strip()
    if not desc:
        return [Finding("desc-missing", name, "it has no description")]
    found: List[Finding] = []
    if len(desc) < 40:
        found.append(Finding("desc-short", name, f"its description is {len(desc)} characters: \"{desc}\""))
    if len(desc) > 1200:
        found.append(Finding("desc-long", name, f"its description is {len(desc):,} characters"))
    vague = sorted({m.group(0).lower() for m in VAGUE.finditer(desc)})
    if vague:
        found.append(Finding("desc-vague", name, f"vague: {', '.join(vague[:5])}"))
    head = words(desc.split(" ", 1)[0])
    if not RETURNS.search(desc) and not (head and head[0] in READ_VERBS | {"lists", "gets", "finds", "searches", "shows", "reads"}):
        found.append(Finding("desc-no-return", name, "it does not say what comes back"))
    return found


def check_annotations(tool: dict, name: str) -> List[Finding]:
    a = annotations(tool)
    found: List[Finding] = []
    if "readOnlyHint" not in a and "destructiveHint" not in a:
        found.append(Finding("annotations-missing", name, "no readOnlyHint or destructiveHint"))
    verb = first_verb(tool)
    ro = a.get("readOnlyHint")
    if ro is True and a.get("destructiveHint") is True:
        found.append(Finding("hint-conflict", name, "readOnlyHint and destructiveHint are both true"))
    if ro is True and verb in CHANGE_VERBS and verb not in READ_VERBS:
        found.append(Finding("readonly-lie", name, f"marked read-only but its name starts with '{verb}'"))
    elif verb in PLAIN_READ and ro is not True and a:
        found.append(Finding("readonly-unmarked", name, f"its name starts with '{verb}' but readOnlyHint is {ro!r}"))
    if verb in DESTRUCTIVE_VERBS and ro is not True and a.get("destructiveHint") is False:
        found.append(Finding("destructive-unmarked", name, f"its name starts with '{verb}' but destructiveHint is false"))
    return found


def check_duplicates(tools: List[dict]) -> List[Finding]:
    found: List[Finding] = []
    seen: Dict[str, int] = {}
    for t in tools:
        n = str(t.get("name") or "")
        seen[n] = seen.get(n, 0) + 1
    for n, c in seen.items():
        if c > 1:
            found.append(Finding("duplicate-name", n, f"{c} tools are named '{n}'"))
    unique = [t for t in tools if seen.get(str(t.get("name") or "")) == 1][:300]
    for i, a in enumerate(unique):
        for b in unique[i + 1:]:
            na, nb = str(a.get("name")), str(b.get("name"))
            why = _similar(na, nb, str(a.get("description") or ""), str(b.get("description") or ""))
            if why:
                found.append(Finding("near-duplicate", na, f"'{na}' and '{nb}' {why}"))
    return found


def _similar(na: str, nb: str, da: str, db: str) -> str:
    if len(na) > 5 and difflib.SequenceMatcher(None, na.lower(), nb.lower()).ratio() >= 0.9:
        if not da or not db or difflib.SequenceMatcher(None, da, db).ratio() >= 0.6:
            return "have nearly the same name"
    if len(da) >= 30 and len(db) >= 30:
        m = difflib.SequenceMatcher(None, da.lower(), db.lower())
        if m.real_quick_ratio() >= 0.9 and m.quick_ratio() >= 0.9 and m.ratio() >= 0.9:
            return "have nearly the same description"
    return ""


def lint_tools(tools: List[dict], *, prefix: str = "", instructions: str = "", capabilities: Optional[dict] = None,
               budget: int = 8000, notes: Optional[List[str]] = None) -> Tuple[List[Finding], dict]:
    findings: List[Finding] = []
    per_tool: Dict[str, int] = {}
    for tool in tools:
        name = str(tool.get("name") or "")
        cost = tokens(tool)
        per_tool[name] = per_tool.get(name, 0) + cost
        findings += check_naming(tool, name, prefix)
        findings += check_description(tool, name)
        findings += check_schema(tool, name)
        findings += check_params(tool, name)
        findings += check_annotations(tool, name)
        for where, text in texts(tool):
            findings += poison(where, text, name)
        if cost > 800:
            findings.append(Finding("token-cost-tool", name, f"about {cost:,} tokens"))
    if instructions:
        findings += poison("server instructions", instructions, "(server)")
    findings += check_duplicates(tools)
    total = sum(per_tool.values())
    if total > budget:
        findings.append(Finding("token-cost-total", "(server)",
                                f"the tool list costs about {total:,} tokens (budget {budget:,})"))
    if tools and capabilities is not None and "tools" not in capabilities:
        findings.append(Finding("protocol-capability", "(server)", "capabilities has no 'tools'"))
    for note in notes or []:
        findings.append(Finding("protocol-noise", "(server)", note))
    stats = {"tools": len(tools), "tokens": total, "per_tool": per_tool,
             "read_only": sum(1 for t in tools if is_read_only(t)),
             "destructive": sum(1 for t in tools if is_destructive(t))}
    return findings, stats
