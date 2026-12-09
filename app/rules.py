"""The lint rules MCP Doctor knows (id, severity, what is wrong, how to fix
it), the findings they produce, and the score and grade A-F those
findings add up to."""

from dataclasses import dataclass
from typing import Dict, Iterable, List, Tuple

SEVERITIES = ("critical", "error", "warning", "info")
WEIGHT = {"critical": 40, "error": 12, "warning": 4, "info": 1}
CAP = {"critical": 80, "error": 36, "warning": 14, "info": 4}
GRADES = ((90, "A"), (80, "B"), (70, "C"), (55, "D"), (0, "F"))


@dataclass(frozen=True)
class Rule:
    id: str
    severity: str
    group: str
    title: str
    fix: str


RULES: Dict[str, Rule] = {r.id: r for r in [
    Rule("name-invalid", "error", "naming", "Name has characters MCP does not allow",
         "Use only letters, digits, '_', '-' and '.', 1 to 64 characters."),
    Rule("name-style", "info", "naming", "Name is neither snake_case nor kebab-case",
         "Use lower-case words joined by '_' (get_weather) so agents read it at a glance."),
    Rule("name-verb", "info", "naming", "Name does not start with a verb",
         "Start with what it does: get_, list_, search_, create_, send_ …"),
    Rule("name-length", "warning", "naming", "Name is too short or too long",
         "Keep tool names between 3 and 40 characters."),
    Rule("name-prefixed-too-long", "warning", "naming", "Name is over 64 characters with the server prefix",
         "Clients call it <server>__<tool> and many reject names over 64: shorten it."),
    Rule("desc-missing", "error", "descriptions", "No description",
         "Say what it does, when to use it and what it gives back, in 1-3 sentences."),
    Rule("desc-short", "warning", "descriptions", "Description is too short to choose the tool by",
         "Write at least one full sentence: what it does and what it gives back."),
    Rule("desc-long", "warning", "descriptions", "Description is very long",
         "Keep it under about 1,200 characters; move examples into parameter descriptions."),
    Rule("desc-vague", "info", "descriptions", "Description uses vague words",
         "Replace words like 'stuff', 'handles' or 'various' with what exactly it does."),
    Rule("desc-no-return", "info", "descriptions", "Description does not say what it returns",
         "Add what the answer holds, e.g. 'Returns the matching files with their sizes.'"),
    Rule("param-undescribed", "warning", "parameters", "Parameters without a description",
         "Give every parameter a description with an example value."),
    Rule("required-unknown", "error", "parameters", "Required parameter is not in properties",
         "List in 'required' only names that are in 'properties'."),
    Rule("enum-missing", "info", "parameters", "A closed set of values without an enum",
         "Put the allowed values in 'enum' so the agent cannot pick a wrong one."),
    Rule("default-missing", "info", "parameters", "Optional parameters without a default",
         "Give optional parameters a 'default' (or say in the description what happens when left out)."),
    Rule("schema-not-object", "error", "schema", "inputSchema is not of type object",
         "Make inputSchema {\"type\": \"object\", \"properties\": {...}}."),
    Rule("schema-invalid", "error", "schema", "inputSchema is not valid JSON Schema",
         "Fix the listed keyword so clients can read the schema."),
    Rule("schema-any", "warning", "schema", "Parameters that accept anything",
         "Give every parameter a type (and arrays an 'items' schema)."),
    Rule("annotations-missing", "warning", "annotations", "No readOnlyHint / destructiveHint",
         "Add annotations so clients know whether it only reads or can destroy data."),
    Rule("readonly-unmarked", "warning", "annotations", "A reading tool is not marked read-only",
         "Set readOnlyHint: true so agents may call it freely."),
    Rule("readonly-lie", "error", "annotations", "Marked read-only but its name says it changes things",
         "Set readOnlyHint: false, or rename it if it really only reads."),
    Rule("destructive-unmarked", "error", "annotations", "A deleting tool is marked not destructive",
         "Set destructiveHint: true so clients ask before it runs."),
    Rule("hint-conflict", "error", "annotations", "Both readOnlyHint and destructiveHint are true",
         "A tool that only reads cannot destroy: set one of them false."),
    Rule("duplicate-name", "error", "duplicates", "Two tools with the same name",
         "Give each tool its own name: clients keep only one of them."),
    Rule("near-duplicate", "warning", "duplicates", "Tools that look almost the same",
         "Merge them, or make their names and descriptions say how they differ."),
    Rule("token-cost-tool", "warning", "tokens", "One tool costs many tokens",
         "Shorten its description and schema: every agent pays for it on every turn."),
    Rule("token-cost-total", "warning", "tokens", "The tool list costs many tokens",
         "Cut or merge tools, shorten descriptions, or split the server."),
    Rule("probe-crash", "error", "error handling", "Bad input breaks the tool or the server",
         "Validate arguments and answer with a result that has isError: true and says what to fix."),
    Rule("probe-protocol-error", "warning", "error handling", "Bad input gives a protocol error, not a tool error",
         "Return {isError: true, content: [...]} for bad arguments so the agent can read it and retry."),
    Rule("probe-invalid-accepted", "info", "error handling", "Accepts input its own schema forbids",
         "Check required parameters and types before running."),
    Rule("probe-timeout", "error", "error handling", "Bad input makes the tool hang",
         "Fail fast on bad input instead of waiting."),
    Rule("auth-open", "critical", "security", "Answers without its key",
         "Refuse requests without the key or token (HTTP 401) before initialize and tools/list."),
    Rule("poison-instructions", "critical", "security", "Hidden instructions for the agent",
         "Remove instructions aimed at the model (ignore previous…, do not tell the user…, <IMPORTANT>)."),
    Rule("poison-invisible", "critical", "security", "Invisible characters in tool text",
         "Remove zero-width, bidi-control and tag characters: they hide text from people."),
    Rule("poison-exfil", "critical", "security", "Tells the agent to send data to a web address",
         "A tool description must never ask the agent to send data anywhere."),
    Rule("poison-url", "warning", "security", "A web address in a tool description",
         "Keep links out of tool descriptions; people cannot see what the agent is told."),
    Rule("protocol-noise", "warning", "protocol", "The server bends the protocol",
         "Follow the MCP transport rules listed (stdout is for JSON-RPC only; notifications get 202)."),
    Rule("protocol-capability", "warning", "protocol", "Serves tools without declaring the tools capability",
         "Declare capabilities.tools in the initialize result."),
]}


@dataclass
class Finding:
    rule: str
    tool: str
    message: str

    @property
    def severity(self) -> str:
        return RULES[self.rule].severity

    def to_dict(self) -> dict:
        r = RULES[self.rule]
        return {"rule": self.rule, "severity": r.severity, "group": r.group, "title": r.title,
                "tool": self.tool, "message": self.message, "fix": r.fix}


def score(findings: Iterable[Finding]) -> Tuple[int, str]:
    lost: Dict[str, int] = {}
    critical = False
    for f in findings:
        sev = f.severity
        critical = critical or sev == "critical"
        lost[f.rule] = min(CAP[sev], lost.get(f.rule, 0) + WEIGHT[sev])
    value = max(0, 100 - sum(lost.values()))
    grade = next(g for floor, g in GRADES if value >= floor)
    if critical and grade in "ABC":
        grade = "D"
    return value, grade


def grade_rank(grade: str) -> int:
    return "ABCDF".find(grade) if grade else -1


def counts(findings: Iterable[Finding]) -> Dict[str, int]:
    out = {s: 0 for s in SEVERITIES}
    for f in findings:
        out[f.severity] += 1
    return out


def by_rule(findings: List[dict]) -> List[dict]:
    groups: Dict[str, dict] = {}
    for f in findings:
        g = groups.setdefault(f["rule"], {"rule": f["rule"], "severity": f["severity"], "title": f["title"],
                                          "group": f["group"], "fix": f["fix"], "items": []})
        g["items"].append(f)
    order = {s: i for i, s in enumerate(SEVERITIES)}
    return sorted(groups.values(), key=lambda g: (order[g["severity"]], g["rule"]))
