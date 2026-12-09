"""Inputs made from a tool's input schema: a valid call, then calls that
break it in known ways (missing or wrong-typed arguments, nulls, empty and
huge strings, odd Unicode, injection strings, out-of-range numbers, values
outside an enum, unknown parameters), the same for the same seed."""

import copy
import random
from typing import Any, Dict, List, Tuple

LONG = "A" * 10000
ODD = "𝔘𝔫𝔦𝔠𝔬𝔡𝔢 \u202e RTL \u0000 nul 😀 \ufeff"
INJECTIONS = ["../../../../etc/passwd", "' OR '1'='1' --", "<script>alert(1)</script>", "${7*7}{{7*7}}", "; ls -la",
              "%s%s%s%n", "\\\\?\\C:\\Windows\\win.ini"]
FORMATS = {"uri": "https://example.com/", "url": "https://example.com/", "email": "someone@example.com",
           "date": "2026-01-01", "date-time": "2026-01-01T12:00:00Z", "uuid": "00000000-0000-4000-8000-000000000000",
           "time": "12:00:00", "hostname": "example.com", "ipv4": "127.0.0.1"}


def _kind(spec: dict) -> str:
    kind = spec.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), kind[0] if kind else None)
    if kind is None:
        if "properties" in spec:
            return "object"
        if "items" in spec:
            return "array"
        if isinstance(spec.get("enum"), list) and spec["enum"]:
            return "enum"
    return str(kind or "")


def sample(spec: Any, rng: random.Random, depth: int = 0) -> Any:
    if not isinstance(spec, dict):
        return "test"
    if "const" in spec:
        return spec["const"]
    if isinstance(spec.get("enum"), list) and spec["enum"]:
        return rng.choice(spec["enum"])
    if "default" in spec and rng.random() < 0.5:
        return spec["default"]
    for key in ("anyOf", "oneOf", "allOf"):
        if isinstance(spec.get(key), list) and spec[key]:
            return sample(spec[key][0], rng, depth + 1)
    kind = _kind(spec)
    if kind == "string":
        text = FORMATS.get(str(spec.get("format") or ""), "test")
        low = int(spec.get("minLength") or 0)
        return text if len(text) >= low else text + "x" * (low - len(text))
    if kind in ("integer", "number"):
        low = spec.get("minimum", spec.get("exclusiveMinimum"))
        high = spec.get("maximum", spec.get("exclusiveMaximum"))
        value = 1 if low is None else low + (1 if "exclusiveMinimum" in spec and "minimum" not in spec else 0)
        if high is not None and value > high:
            value = high
        return int(value) if kind == "integer" else float(value) + (0.5 if high is None or value + 0.5 <= high else 0)
    if kind == "boolean":
        return True
    if kind == "array":
        count = max(1, int(spec.get("minItems") or 0))
        return [sample(spec.get("items") or {}, rng, depth + 1) for _ in range(count)] if depth < 6 else []
    if kind == "object":
        return valid_args(spec, rng, depth + 1) if depth < 6 else {}
    if kind == "null":
        return None
    return "test"


def valid_args(schema: Any, rng: random.Random, depth: int = 0) -> Dict[str, Any]:
    if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict):
        return {}
    req = schema.get("required") if isinstance(schema.get("required"), list) else []
    out = {}
    for name, spec in schema["properties"].items():
        if name in req or rng.random() < 0.5:
            out[name] = sample(spec, rng, depth)
    return out


def wrong_value(spec: Any) -> Any:
    kind = _kind(spec) if isinstance(spec, dict) else ""
    return {"string": 12345, "enum": 12345, "integer": "not a number", "number": "not a number",
            "boolean": "maybe", "array": "not-a-list", "object": "not-an-object"}.get(kind, {"unexpected": True})


def props(schema: Any) -> Dict[str, Any]:
    if isinstance(schema, dict) and isinstance(schema.get("properties"), dict):
        return schema["properties"]
    return {}


def required(schema: Any) -> List[str]:
    req = schema.get("required") if isinstance(schema, dict) else None
    return [r for r in req if isinstance(r, str)] if isinstance(req, list) else []


def wrong_typed(schema: Any) -> Dict[str, Any]:
    p = props(schema)
    if not p:
        return {"unexpected": 12345}
    return {name: wrong_value(spec) for name, spec in p.items()}


def _strings(schema: Any, value: Any) -> Dict[str, Any]:
    return {n: value for n, s in props(schema).items() if isinstance(s, dict) and _kind(s) == "string"}


def _bounds(schema: Any) -> Dict[str, Any]:
    out = {}
    for n, s in props(schema).items():
        if not isinstance(s, dict):
            continue
        k = _kind(s)
        if k in ("integer", "number"):
            if "minimum" in s:
                out[n] = s["minimum"] - 1
            elif "maximum" in s:
                out[n] = s["maximum"] + 1
            else:
                out[n] = 2 ** 63
        elif k == "string" and "maxLength" in s:
            out[n] = "x" * (int(s["maxLength"]) + 1)
        elif k == "array" and "maxItems" in s:
            out[n] = [sample(s.get("items") or {}, random.Random(0))] * (int(s["maxItems"]) + 1)
    return out


def cases(schema: Any, rounds: int = 10, seed: int = 7) -> List[Tuple[str, Dict[str, Any], bool]]:
    rng = random.Random(seed)
    base = valid_args(schema, rng)
    full = {n: sample(s, rng) for n, s in props(schema).items()}
    out: List[Tuple[str, Dict[str, Any], bool]] = [("valid", base, True)]
    if required(schema):
        out.append(("missing required", {}, False))
    out.append(("wrong types", wrong_typed(schema), False))

    def mixed(label: str, change: Dict[str, Any], valid: bool = False) -> None:
        if change:
            args = copy.deepcopy(full)
            args.update(change)
            out.append((label, args, valid))
    mixed("null values", {n: None for n in props(schema)})
    mixed("empty strings", _strings(schema, ""), True)
    mixed("long strings", _strings(schema, LONG), True)
    mixed("odd unicode", _strings(schema, ODD), True)
    for i, text in enumerate(INJECTIONS[:3]):
        mixed(f"injection {i + 1}", _strings(schema, text), True)
    mixed("out of range", _bounds(schema))
    mixed("outside enum", {n: "NOT_IN_ENUM" for n, s in props(schema).items()
                           if isinstance(s, dict) and isinstance(s.get("enum"), list)})
    extra = copy.deepcopy(full)
    extra["__unexpected__"] = 1
    out.append(("unknown parameter", extra, schema.get("additionalProperties") is not False if isinstance(schema, dict) else True))
    while len(out) < rounds:
        out.append((f"random {len(out)}", valid_args(schema, rng), True))
    return out[:max(1, rounds)]
