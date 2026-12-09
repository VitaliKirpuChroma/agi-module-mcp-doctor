"""Text for the agent: compact tables, paging lines and human sizes, so a
tool's answer costs few tokens and still says everything."""

import datetime
import decimal
from typing import Any, Iterable, List, Optional, Sequence, Tuple, Union

Column = Union[str, Tuple[str, str]]


def cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.2f}".rstrip("0").rstrip(".") if value != int(value) else str(int(value))
    return " ".join(str(value).replace("|", "/").split())


def _get(row: Any, key: str) -> Any:
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return getattr(row, key, None)


def table(rows: Iterable[Any], columns: Sequence[Column]) -> str:
    keys = [c if isinstance(c, str) else c[0] for c in columns]
    labels = [c if isinstance(c, str) else c[1] for c in columns]
    lines = [" | ".join(labels)]
    for row in rows:
        lines.append(" | ".join(cell(_get(row, k)) for k in keys))
    return "\n".join(lines)


def more(shown: int, total: int, offset: int = 0, noun: str = "rows") -> str:
    if offset + shown >= total:
        return ""
    return f"Showing {offset + 1}-{offset + shown} of {total} {noun}. Pass offset={offset + shown} for the next ones."


def clip(text: Any, limit: int = 200) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


def plural(n: Union[int, float], one: str, many: str = "") -> str:
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def human_bytes(n: Union[int, float]) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" or n >= 100 else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_duration(seconds: Union[int, float]) -> str:
    seconds = float(seconds or 0)
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, secs = divmod(int(seconds), 60)
    if minutes < 60:
        return f"{minutes} min {secs} s" if secs else f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    return f"{hours // 24} d {hours % 24} h"


def ago(when: Union[float, datetime.datetime], now: Optional[float] = None) -> str:
    stamp = when.timestamp() if isinstance(when, datetime.datetime) else float(when)
    current = datetime.datetime.now().timestamp() if now is None else now
    gap = max(0.0, current - stamp)
    if gap < 60:
        return "just now"
    if gap < 3600:
        return f"{int(gap // 60)} min ago"
    if gap < 86400:
        return f"{int(gap // 3600)} h ago"
    if gap < 86400 * 60:
        return f"{int(gap // 86400)} d ago"
    return datetime.datetime.fromtimestamp(stamp).strftime("%Y-%m-%d")


def money(amount: Any, currency: str = "", places: int = 2) -> str:
    value = amount if isinstance(amount, decimal.Decimal) else decimal.Decimal(str(amount))
    step = decimal.Decimal(1).scaleb(-places)
    text = f"{value.quantize(step, rounding=decimal.ROUND_HALF_UP):,.{places}f}"
    return f"{text} {currency}".strip()


def percent(part: Union[int, float], whole: Union[int, float]) -> str:
    return "0%" if not whole else f"{100 * part / whole:.0f}%"


def lines(*parts: Any) -> str:
    out: List[str] = []
    for part in parts:
        if part is None or part == "":
            continue
        out.append(str(part))
    return "\n".join(out)
