"""What MCP Doctor keeps in its data folder (one SQLite file): the saved
servers with what was last listed, lint reports, snapshots and fuzz runs."""

import json
import time
from pathlib import Path
from typing import Any, List, Optional, Union

from kit import Store

from .client import ServerSpec

MIGRATIONS = [
    """CREATE TABLE servers (name TEXT PRIMARY KEY, spec TEXT NOT NULL, info TEXT NOT NULL DEFAULT '{}',
         tools TEXT NOT NULL DEFAULT '[]', prompts TEXT NOT NULL DEFAULT '[]', resources TEXT NOT NULL DEFAULT '[]',
         created REAL NOT NULL, checked REAL);
       CREATE TABLE reports (id INTEGER PRIMARY KEY AUTOINCREMENT, server TEXT NOT NULL, created REAL NOT NULL,
         score INTEGER NOT NULL, grade TEXT NOT NULL, data TEXT NOT NULL);
       CREATE INDEX reports_server ON reports(server, id);
       CREATE TABLE snapshots (id INTEGER PRIMARY KEY AUTOINCREMENT, server TEXT NOT NULL, created REAL NOT NULL,
         digest TEXT NOT NULL, tool_count INTEGER NOT NULL, change TEXT NOT NULL DEFAULT '', data TEXT NOT NULL);
       CREATE INDEX snapshots_server ON snapshots(server, id);
       CREATE TABLE fuzz_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, server TEXT NOT NULL, created REAL NOT NULL,
         data TEXT NOT NULL);""",
]


def _j(text: Optional[str], default: Any) -> Any:
    try:
        return json.loads(text) if text else default
    except ValueError:
        return default


class DoctorStore:
    def __init__(self, path: Union[str, Path]):
        self.db = Store(path, MIGRATIONS)

    def save_server(self, spec: ServerSpec, info: dict, tools: List[dict], prompts: List[dict],
                    resources: List[dict]) -> None:
        now = time.time()
        self.db.run("""INSERT INTO servers (name, spec, info, tools, prompts, resources, created, checked)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(name) DO UPDATE SET spec=excluded.spec, info=excluded.info, tools=excluded.tools,
                       prompts=excluded.prompts, resources=excluded.resources, checked=excluded.checked""",
                    (spec.name, json.dumps(spec.to_dict()), json.dumps(info), json.dumps(tools), json.dumps(prompts),
                     json.dumps(resources), now, now))

    def update_tools(self, name: str, tools: List[dict]) -> None:
        self.db.run("UPDATE servers SET tools=?, checked=? WHERE name=?", (json.dumps(tools), time.time(), name))

    def server(self, name: str) -> Optional[dict]:
        row = self.db.one("SELECT * FROM servers WHERE name=? COLLATE NOCASE", (name,))
        return self._server(row) if row else None

    def servers(self) -> List[dict]:
        return [self._server(r) for r in self.db.rows("SELECT * FROM servers ORDER BY name COLLATE NOCASE")]

    def _server(self, row) -> dict:
        last = self.db.one("SELECT score, grade, created FROM reports WHERE server=? ORDER BY id DESC LIMIT 1",
                           (row["name"],))
        snaps = self.db.value("SELECT COUNT(*) FROM snapshots WHERE server=?", (row["name"],), 0)
        return {"name": row["name"], "spec": ServerSpec.from_dict(_j(row["spec"], {})), "info": _j(row["info"], {}),
                "tools": _j(row["tools"], []), "prompts": _j(row["prompts"], []),
                "resources": _j(row["resources"], []), "created": row["created"], "checked": row["checked"],
                "grade": last["grade"] if last else "", "score": last["score"] if last else None,
                "linted": last["created"] if last else None, "snapshots": snaps}

    def delete_server(self, name: str) -> bool:
        with self.db.tx() as db:
            gone = db.execute("DELETE FROM servers WHERE name=?", (name,)).rowcount
            for table in ("reports", "snapshots", "fuzz_runs"):
                db.execute(f"DELETE FROM {table} WHERE server=?", (name,))
        return gone > 0

    def add_report(self, server: str, score: int, grade: str, data: dict) -> int:
        return self.db.run("INSERT INTO reports (server, created, score, grade, data) VALUES (?, ?, ?, ?, ?)",
                           (server, time.time(), score, grade, json.dumps(data))).lastrowid

    def reports(self, server: str, limit: int = 2) -> List[dict]:
        rows = self.db.rows("SELECT * FROM reports WHERE server=? ORDER BY id DESC LIMIT ?", (server, limit))
        return [{"id": r["id"], "created": r["created"], "score": r["score"], "grade": r["grade"],
                 **_j(r["data"], {})} for r in rows]

    def grades(self, server: str, limit: int = 20) -> List[dict]:
        rows = self.db.rows("SELECT id, created, score, grade FROM reports WHERE server=? ORDER BY id DESC LIMIT ?",
                            (server, limit))
        return [dict(r) for r in rows]

    def add_snapshot(self, server: str, snap: dict, change: str) -> int:
        return self.db.run("INSERT INTO snapshots (server, created, digest, tool_count, change, data) "
                           "VALUES (?, ?, ?, ?, ?, ?)",
                           (server, time.time(), snap["digest"], len(snap["hashes"]), change,
                            json.dumps(snap))).lastrowid

    def snapshots(self, server: str, limit: int = 50) -> List[dict]:
        rows = self.db.rows("SELECT id, created, digest, tool_count, change FROM snapshots WHERE server=? "
                            "ORDER BY id DESC LIMIT ?", (server, limit))
        return [dict(r) for r in rows]

    def snapshot(self, server: str, snap_id: Optional[int] = None, before: Optional[int] = None) -> Optional[dict]:
        if snap_id is not None:
            row = self.db.one("SELECT * FROM snapshots WHERE server=? AND id=?", (server, snap_id))
        elif before is not None:
            row = self.db.one("SELECT * FROM snapshots WHERE server=? AND id<? ORDER BY id DESC LIMIT 1",
                              (server, before))
        else:
            row = self.db.one("SELECT * FROM snapshots WHERE server=? ORDER BY id DESC LIMIT 1", (server,))
        if row is None:
            return None
        return {"id": row["id"], "created": row["created"], "digest": row["digest"], "change": row["change"],
                **_j(row["data"], {})}

    def watched(self) -> List[str]:
        return [r["server"] for r in self.db.rows("SELECT DISTINCT server FROM snapshots ORDER BY server")]

    def add_fuzz(self, server: str, data: dict) -> int:
        return self.db.run("INSERT INTO fuzz_runs (server, created, data) VALUES (?, ?, ?)",
                           (server, time.time(), json.dumps(data))).lastrowid

    def last_fuzz(self, server: str) -> Optional[dict]:
        row = self.db.one("SELECT * FROM fuzz_runs WHERE server=? ORDER BY id DESC LIMIT 1", (server,))
        return {"id": row["id"], "created": row["created"], **_j(row["data"], {})} if row else None

    def close(self) -> None:
        self.db.close()
