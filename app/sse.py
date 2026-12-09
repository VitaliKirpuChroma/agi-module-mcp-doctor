"""Server-Sent Events: turns a stream of lines into events (event type, data,
id), as the HTML standard reads them, so a Streamable HTTP answer can be
read message by message as it arrives."""

import re
from dataclasses import dataclass
from typing import Iterable, Iterator, Optional

_EOL = re.compile(rb"[\r\n]")


@dataclass
class Event:
    data: str
    event: str = "message"
    id: Optional[str] = None


def _field(line: str):
    if ":" not in line:
        return line, ""
    name, _, value = line.partition(":")
    return name, value[1:] if value.startswith(" ") else value


def events(lines: Iterable[str]) -> Iterator[Event]:
    data: list = []
    kind = ""
    last_id: Optional[str] = None
    for raw in lines:
        line = raw.rstrip("\r\n")
        if line == "":
            if data:
                yield Event("\n".join(data), kind or "message", last_id)
            data, kind = [], ""
            continue
        if line.startswith(":"):
            continue
        name, value = _field(line)
        if name == "data":
            data.append(value)
        elif name == "event":
            kind = value
        elif name == "id" and "\0" not in value:
            last_id = value
    if data:
        yield Event("\n".join(data), kind or "message", last_id)


def split_lines(chunks: Iterable[bytes]) -> Iterator[str]:
    pending = b""
    for chunk in chunks:
        pending += chunk
        while True:
            found = _EOL.search(pending)
            if found is None:
                break
            cut = found.start()
            end = cut + 1
            if pending[cut] == 13:
                if cut + 1 < len(pending) and pending[cut + 1] == 10:
                    end = cut + 2
                elif cut + 1 == len(pending):
                    break
            yield pending[:cut].decode("utf-8", "replace")
            pending = pending[end:]
    if pending:
        yield pending.rstrip(b"\r").decode("utf-8", "replace")


def parse(text: str) -> list:
    return list(events(split_lines([text.encode("utf-8")])))
