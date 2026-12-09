"""Tools: the Tool every tool implements, the registry that holds them and
checks their definitions and arguments (so the agent reads what to fix and
tries again), and helpers that write an input schema in which every
parameter says what it is for."""

import difflib
import json
import math
import re
import traceback
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

NAME = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
TRUE = ("true", "yes", "1", "on")
FALSE = ("false", "no", "0", "off")


class ToolError(Exception):
    pass


class Cancelled(Exception):
    pass


@dataclass
class Result:
    text: str = ""
    data: Any = None
    images: List[Tuple[bytes, str]] = field(default_factory=list)
    files: List[str] = field(default_factory=list)
    is_error: bool = False


class Context:
    def __init__(self, on_progress: Optional[Callable[[float, Optional[float], str], None]] = None,
                 is_cancelled: Optional[Callable[[], bool]] = None):
        self._on_progress = on_progress
        self._is_cancelled = is_cancelled
        self._cancelled = False

    def progress(self, done: float, total: Optional[float] = None, message: str = "") -> None:
        if self._on_progress is not None:
            self._on_progress(done, total, message)

    @property
    def cancelled(self) -> bool:
        if not self._cancelled and self._is_cancelled is not None and self._is_cancelled():
            self._cancelled = True
        return self._cancelled

    def cancel(self) -> None:
        self._cancelled = True

    def check(self) -> None:
        if self.cancelled:
            raise Cancelled("stopped")


def obj(properties: Optional[Dict[str, dict]] = None, required: Sequence[str] = ()) -> dict:
    schema: Dict[str, Any] = {"type": "object", "properties": dict(properties or {}), "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    return schema


def _param(kind: str, description: str, **extra: Any) -> dict:
    spec: Dict[str, Any] = {"type": kind, "description": description}
    spec.update({k: v for k, v in extra.items() if v is not None})
    return spec


def string(description: str, *, enum: Optional[Sequence[str]] = None, default: Optional[str] = None,
           pattern: Optional[str] = None, max_length: Optional[int] = None) -> dict:
    return _param("string", description, enum=list(enum) if enum else None, default=default,
                  pattern=pattern, maxLength=max_length)


def integer(description: str, *, minimum: Optional[int] = None, maximum: Optional[int] = None,
            default: Optional[int] = None) -> dict:
    return _param("integer", description, minimum=minimum, maximum=maximum, default=default)


def number(description: str, *, minimum: Optional[float] = None, maximum: Optional[float] = None,
           default: Optional[float] = None) -> dict:
    return _param("number", description, minimum=minimum, maximum=maximum, default=default)


def boolean(description: str, *, default: Optional[bool] = None) -> dict:
    return _param("boolean", description, default=default)


def array(description: str, items: dict, *, min_items: Optional[int] = None, max_items: Optional[int] = None) -> dict:
    return _param("array", description, items=items, minItems=min_items, maxItems=max_items)


def mapping(description: str, properties: Optional[Dict[str, dict]] = None, required: Sequence[str] = ()) -> dict:
    spec = _param("object", description)
    if properties is not None:
        spec["properties"] = dict(properties)
        spec["additionalProperties"] = False
        if required:
            spec["required"] = list(required)
    return spec


def _short(value: Any, limit: int = 40) -> str:
    text = str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _coerce(name: str, spec: dict, value: Any) -> Any:
    kind = spec.get("type")
    if kind == "string":
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise ValueError(f"'{name}' must be text")
        text = value if isinstance(value, str) else str(value)
        choices = spec.get("enum")
        if choices:
            for choice in choices:
                if str(choice).lower() == text.strip().lower():
                    return choice
            raise ValueError(f"'{name}' must be one of {', '.join(map(str, choices))} (got '{_short(text)}')")
        if "maxLength" in spec and len(text) > spec["maxLength"]:
            raise ValueError(f"'{name}' is longer than {spec['maxLength']} characters")
        if spec.get("pattern") and not re.search(spec["pattern"], text):
            raise ValueError(f"'{name}' does not look right (got '{_short(text)}'): {spec.get('description', '')}")
        return text
    if kind in ("integer", "number"):
        if isinstance(value, str):
            try:
                value = float(value.strip())
            except ValueError:
                raise ValueError(f"'{name}' must be a number (got '{_short(value)}')") from None
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"'{name}' must be a number")
        if kind == "integer":
            if float(value) != int(value):
                raise ValueError(f"'{name}' must be a whole number (got {value})")
            value = int(value)
        if "minimum" in spec and value < spec["minimum"]:
            raise ValueError(f"'{name}' must be at least {spec['minimum']} (got {value})")
        if "maximum" in spec and value > spec["maximum"]:
            raise ValueError(f"'{name}' must be at most {spec['maximum']} (got {value})")
        return value
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        if isinstance(value, str) and value.strip().lower() in TRUE + FALSE:
            return value.strip().lower() in TRUE
        raise ValueError(f"'{name}' must be true or false")
    if kind == "array":
        if isinstance(value, str) and value.strip().startswith("["):
            try:
                value = json.loads(value)
            except ValueError:
                pass
        if not isinstance(value, list):
            value = [value]
        items = spec.get("items") or {}
        value = [_coerce(f"{name}[{i}]", items, v) for i, v in enumerate(value)]
        if "minItems" in spec and len(value) < spec["minItems"]:
            raise ValueError(f"'{name}' needs at least {spec['minItems']}")
        if "maxItems" in spec and len(value) > spec["maxItems"]:
            raise ValueError(f"'{name}' takes at most {spec['maxItems']} (got {len(value)})")
        return value
    if kind == "object":
        if isinstance(value, str) and value.strip().startswith("{"):
            try:
                value = json.loads(value)
            except ValueError:
                pass
        if not isinstance(value, dict):
            raise ValueError(f"'{name}' must be an object")
        if spec.get("properties") is not None:
            try:
                return check_args(spec, value, name + ".")
            except ToolError as e:
                raise ValueError(str(e)) from None
        return value
    return value


def check_args(schema: dict, args: Any, prefix: str = "") -> dict:
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolError("the arguments must be an object of named parameters")
    props: Dict[str, dict] = schema.get("properties") or {}
    required = schema.get("required") or []
    closed = schema.get("additionalProperties", True) is False
    problems: List[str] = []
    wrong: List[str] = []
    clean: Dict[str, Any] = {}
    for name, value in args.items():
        spec = props.get(name)
        if spec is None:
            if not closed:
                clean[name] = value
                continue
            near = difflib.get_close_matches(str(name), list(props), 1, 0.6)
            problems.append(f"'{prefix}{name}' is not a parameter" + (f": did you mean '{near[0]}'?" if near else ""))
            continue
        if value is None:
            continue
        try:
            value = _coerce(prefix + name, spec, value)
        except ValueError as e:
            problems.extend(str(e).splitlines())
            wrong.append(name)
            continue
        if name in required and isinstance(value, str) and not value.strip():
            continue
        clean[name] = value
    for name in required:
        if name not in clean and name not in wrong:
            why = str(props.get(name, {}).get("description", "")).rstrip(".")
            problems.append(f"'{prefix}{name}' is required" + (f": {why}" if why else ""))
    for name, spec in props.items():
        if name not in clean and "default" in spec:
            clean[name] = spec["default"]
    if problems:
        raise ToolError("\n".join(problems))
    return clean


class Tool(ABC):
    name: str = ""
    title: str = ""
    description: str = ""
    input_schema: dict = obj()
    output_schema: Optional[dict] = None
    structured: bool = False
    read_only: bool = False
    destructive: bool = False
    idempotent: bool = False
    open_world: bool = False

    @abstractmethod
    def run(self, args: dict, ctx: Context) -> Any: ...

    def definition(self) -> dict:
        annotations: Dict[str, Any] = {
            "readOnlyHint": bool(self.read_only),
            "destructiveHint": bool(self.destructive),
            "idempotentHint": bool(self.idempotent or self.read_only),
            "openWorldHint": bool(self.open_world),
        }
        out: Dict[str, Any] = {"name": self.name}
        if self.title:
            out["title"] = self.title
            annotations["title"] = self.title
        out["description"] = self.description
        out["inputSchema"] = self.input_schema
        if self.output_schema is not None:
            out["outputSchema"] = self.output_schema
        out["annotations"] = annotations
        return out

    def signature(self) -> str:
        props = self.input_schema.get("properties") or {}
        required = self.input_schema.get("required") or []
        if not props:
            return "none"
        return ", ".join(name + (" (required)" if name in required else "") for name in props)

    def problems(self) -> List[str]:
        found: List[str] = []
        if not NAME.match(self.name or ""):
            found.append(f"tool {self.name!r}: a name is 2 to 40 of a-z, 0-9 and _, starting with a letter")
        words = len((self.description or "").strip())
        if words < 40:
            found.append(f"tool {self.name}: say what it does and what it gives back (40 characters or more)")
        if words > 900:
            found.append(f"tool {self.name}: its description is {words} characters; keep it under 900")
        if self.read_only and self.destructive:
            found.append(f"tool {self.name}: both read_only and destructive")
        schema = self.input_schema
        if not isinstance(schema, dict) or schema.get("type") != "object":
            found.append(f"tool {self.name}: input_schema must be of type object (use obj())")
            return found
        props = schema.get("properties") or {}
        for name in schema.get("required") or []:
            if name not in props:
                found.append(f"tool {self.name}: required parameter {name} is not in its properties")
        for name, spec in props.items():
            if not isinstance(spec, dict) or not spec.get("type"):
                found.append(f"tool {self.name}: parameter {name} has no type")
            elif len(str(spec.get("description", "")).strip()) < 8:
                found.append(f"tool {self.name}: parameter {name} does not say what it is for")
        return found


def as_result(value: Any) -> Result:
    if isinstance(value, Result):
        return value
    if value is None:
        return Result("Done.")
    if isinstance(value, str):
        return Result(value)
    return Result(json.dumps(value, ensure_ascii=False, default=str), data=value)


class ToolRegistry:
    def __init__(self, tools: Sequence[Tool] = ()):
        self._tools: Dict[str, Tool] = {}
        for tool in tools:
            self.add(tool)

    def add(self, tool: Tool) -> None:
        problems = tool.problems()
        if tool.name in self._tools:
            problems.append(f"two tools named {tool.name}")
        if problems:
            raise ValueError("; ".join(problems))
        self._tools[tool.name] = tool

    def extend(self, tools: Sequence[Tool]) -> None:
        for tool in tools:
            self.add(tool)

    def find(self, name: Any) -> Optional[Tool]:
        return self._tools.get(name) if isinstance(name, str) else None

    def names(self) -> List[str]:
        return list(self._tools)

    def definitions(self) -> List[dict]:
        return [tool.definition() for tool in self._tools.values()]

    def __iter__(self) -> Iterator[Tool]:
        return iter(self._tools.values())

    def __len__(self) -> int:
        return len(self._tools)

    def call(self, name: str, args: Any = None, ctx: Optional[Context] = None) -> Result:
        tool = self.find(name)
        if tool is None:
            return Result(f"There is no tool named '{name}'. The tools are: {', '.join(self.names())}.", is_error=True)
        try:
            clean = check_args(tool.input_schema, args)
        except ToolError as e:
            listed = "\n".join("- " + line for line in str(e).splitlines())
            return Result(f"{name} was not run. Fix its arguments and call it again:\n{listed}\n"
                          f"Its parameters: {tool.signature()}.", is_error=True)
        try:
            return as_result(tool.run(clean, ctx or Context()))
        except ToolError as e:
            return Result(str(e), is_error=True)
        except Cancelled:
            return Result(f"{name} was stopped before it finished.", is_error=True)
        except Exception as e:
            traceback.print_exc()
            return Result(f"{name} failed: {type(e).__name__}: {e}", is_error=True)
