"""Storage: one SQLite file used safely from many threads (the server has
one per request, jobs have their own), with numbered migrations: each
entry of the list runs once, in order, and is never edited afterwards."""

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, List, Optional, Sequence, Union

Migration = Union[str, Callable[[sqlite3.Connection], None]]


class Store:
    def __init__(self, path: Union[str, Path], migrations: Sequence[Migration] = ()):
        self._lock = threading.RLock()
        memory = str(path) == ":memory:"
        if not memory:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.execute("PRAGMA busy_timeout=5000")
        if not memory:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
        self._migrate(migrations)

    def _migrate(self, migrations: Sequence[Migration]) -> None:
        with self._lock:
            have = self._db.execute("PRAGMA user_version").fetchone()[0]
            for number, step in enumerate(migrations[have:], start=have + 1):
                try:
                    if callable(step):
                        self._db.execute("BEGIN")
                        step(self._db)
                        self._db.execute(f"PRAGMA user_version={number}")
                        self._db.execute("COMMIT")
                    else:
                        self._db.executescript(f"BEGIN;\n{step}\n;PRAGMA user_version={number};\nCOMMIT;")
                except Exception:
                    if self._db.in_transaction:
                        self._db.execute("ROLLBACK")
                    raise

    def rows(self, sql: str, params: Sequence[Any] = ()) -> List[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, params).fetchall()

    def one(self, sql: str, params: Sequence[Any] = ()) -> Optional[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, params).fetchone()

    def value(self, sql: str, params: Sequence[Any] = (), default: Any = None) -> Any:
        row = self.one(sql, params)
        return default if row is None or row[0] is None else row[0]

    def run(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, params)

    def run_many(self, sql: str, rows: Sequence[Sequence[Any]]) -> None:
        with self.tx() as db:
            db.executemany(sql, rows)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            if self._db.in_transaction:
                yield self._db
                return
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise
            else:
                self._db.execute("COMMIT")

    def close(self) -> None:
        with self._lock:
            self._db.close()
