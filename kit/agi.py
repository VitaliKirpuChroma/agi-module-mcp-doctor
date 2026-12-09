"""The AGI client: tells the AGI about events (automations can start on
them) and sends the person notices, with the module's key, in the
background and in order. Run alone (no AGI address) it sends nothing."""

import json
import queue
import threading
import urllib.request
from typing import Callable, Dict, List, Optional, Protocol, Tuple

LEVELS = ("info", "ok", "warn", "error")


class Agi(Protocol):
    def event(self, type_: str, text: str = "", *, key: str = "", name: str = "", notify: bool = False) -> None: ...

    def notify(self, text: str, level: str = "info") -> None: ...


class HttpAgi:
    def __init__(self, url: str, key: str, *, background: bool = True, timeout: float = 5.0,
                 log: Callable[[str], None] = print):
        self._url = (url or "").rstrip("/")
        self._key = key
        self._timeout = timeout
        self._log = log
        self._queue: Optional["queue.Queue[Tuple[str, dict]]"] = None
        if background and self.connected:
            self._queue = queue.Queue(maxsize=200)
            threading.Thread(target=self._drain, name="agi-client", daemon=True).start()

    @property
    def connected(self) -> bool:
        return bool(self._url and self._key)

    def event(self, type_: str, text: str = "", *, key: str = "", name: str = "", notify: bool = False) -> None:
        body = {"type": type_, "text": text}
        if key:
            body["key"] = key
        if name:
            body["name"] = name
        if notify:
            body["notify"] = True
        self._post("/api/v1/module/event", body)

    def notify(self, text: str, level: str = "info") -> None:
        self._post("/api/v1/module/notify", {"text": text, "level": level if level in LEVELS else "info"})

    def settings(self) -> Dict[str, str]:
        if not self.connected:
            return {}
        req = urllib.request.Request(self._url + "/api/v1/module/settings",
                                     headers={"Authorization": "Bearer " + self._key})
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as res:
                got = json.loads(res.read().decode("utf-8"))
            return {str(k): str(v) for k, v in (got.get("settings") or {}).items()}
        except Exception as e:
            self._log(f"could not read the settings from the AGI: {e}")
            return {}

    def flush(self, timeout: float = 5.0) -> None:
        if self._queue is None:
            return
        done = threading.Event()
        self._queue.put(("", {"done": done}))
        done.wait(timeout)

    def _post(self, path: str, body: dict) -> None:
        if not self.connected:
            return
        if self._queue is None:
            self._send(path, body)
            return
        try:
            self._queue.put_nowait((path, body))
        except queue.Full:
            self._log("too much waiting to be told to the AGI: dropped one")

    def _drain(self) -> None:
        while True:
            path, body = self._queue.get()
            if not path:
                body["done"].set()
                continue
            self._send(path, body)

    def _send(self, path: str, body: dict) -> None:
        req = urllib.request.Request(
            self._url + path, data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Authorization": "Bearer " + self._key, "Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=self._timeout).close()
        except Exception as e:
            self._log(f"could not tell the AGI: {e}")


class RecordingAgi:
    def __init__(self):
        self.events: List[dict] = []
        self.notices: List[Tuple[str, str]] = []

    def event(self, type_: str, text: str = "", *, key: str = "", name: str = "", notify: bool = False) -> None:
        self.events.append({"type": type_, "text": text, "key": key, "name": name, "notify": notify})

    def notify(self, text: str, level: str = "info") -> None:
        self.notices.append((text, level))

    def types(self) -> List[str]:
        return [e["type"] for e in self.events]
