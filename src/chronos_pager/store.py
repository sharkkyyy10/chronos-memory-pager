"""SQLite storage for pages, epochs and per-namespace state."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Final

import msgpack

from chronos_pager.pages import Body, Page, make_page, pack, unpack

SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS pages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,
  epoch INTEGER NOT NULL,
  created INTEGER NOT NULL,
  tokens INTEGER NOT NULL,
  last_access INTEGER NOT NULL,
  refcount INTEGER NOT NULL,
  cow_parent INTEGER,
  body BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS refs (
  ns TEXT NOT NULL,
  page INTEGER NOT NULL REFERENCES pages(id),
  cold INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (ns, page)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS refs_by_page ON refs(page);
CREATE TABLE IF NOT EXISTS epochs (
  ns TEXT NOT NULL,
  id INTEGER NOT NULL,
  start INTEGER NOT NULL,
  "end" INTEGER NOT NULL,
  summary_page INTEGER,
  PRIMARY KEY (ns, id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS state (ns TEXT PRIMARY KEY, value BLOB NOT NULL) WITHOUT ROWID;
"""


class Store:
    """All pages of one database file. Namespaces hold references to pages, like page tables."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._db = sqlite3.connect(self.path, isolation_level=None)
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA synchronous = NORMAL")
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(SCHEMA)
        self._depth = 0
        self.pages: dict[int, Page] = {}
        self._reload()

    def _reload(self) -> None:
        self.pages.clear()
        for row in self._db.execute(
            "SELECT id, epoch, last_access, refcount, cow_parent, body FROM pages ORDER BY id"
        ).fetchall():
            self._load(*row)

    def _load(
        self, page_id: int, epoch: int, last_access: int, refcount: int, cow_parent: int | None, body: bytes
    ) -> None:
        page = make_page(page_id, epoch, unpack(body))
        page.last_access, page.refcount, page.cow_parent = last_access, refcount, cow_parent
        self.pages[page_id] = page

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Group writes. Inner transactions join the outer one."""
        if self._depth == 0:
            self._db.execute("BEGIN IMMEDIATE")
        self._depth += 1
        try:
            yield
        except BaseException:
            self._depth -= 1
            if self._depth == 0:
                self._db.execute("ROLLBACK")
                self._reload()
            raise
        self._depth -= 1
        if self._depth == 0:
            self._db.execute("COMMIT")

    def insert(self, ns: str, epoch: int, body: Body, cow_parent: int | None = None) -> Page:
        """Store a new page that only ``ns`` refers to."""
        with self.transaction():
            cursor = self._db.execute(
                "INSERT INTO pages (kind, epoch, created, tokens, last_access, refcount, cow_parent, body)"
                " VALUES (?, ?, ?, 0, ?, 1, ?, x'')",
                (body.kind, epoch, body.created, body.created, cow_parent),
            )
            assert cursor.lastrowid is not None
            page = make_page(cursor.lastrowid, epoch, body)
            page.cow_parent = cow_parent
            self._db.execute(
                "UPDATE pages SET tokens = ?, body = ? WHERE id = ?", (page.tokens, pack(body), page.id)
            )
            self._db.execute("INSERT INTO refs (ns, page) VALUES (?, ?)", (ns, page.id))
        self.pages[page.id] = page
        return page

    def refs(self, ns: str) -> dict[int, bool]:
        """Pages that ``ns`` can see, and whether each one is cold (compacted away)."""
        rows = self._db.execute("SELECT page, cold FROM refs WHERE ns = ? ORDER BY page", (ns,))
        return {page: bool(cold) for page, cold in rows}

    def set_cold(self, ns: str, page_ids: Iterable[int], cold: bool) -> None:
        with self.transaction():
            self._db.executemany(
                "UPDATE refs SET cold = ? WHERE ns = ? AND page = ?", [(int(cold), ns, p) for p in page_ids]
            )

    def touch(self, page_ids: Iterable[int], t: int) -> None:
        """Record an access."""
        ids = list(page_ids)
        for page_id in ids:
            self.pages[page_id].last_access = t
        with self.transaction():
            self._db.executemany("UPDATE pages SET last_access = ? WHERE id = ?", [(t, p) for p in ids])

    def namespaces(self) -> list[str]:
        return [ns for (ns,) in self._db.execute("SELECT DISTINCT ns FROM refs ORDER BY ns")]

    def get_state(self, ns: str) -> dict[str, Any] | None:
        row = self._db.execute("SELECT value FROM state WHERE ns = ?", (ns,)).fetchone()
        return None if row is None else msgpack.unpackb(row[0], strict_map_key=False)

    def put_state(self, ns: str, value: dict[str, Any]) -> None:
        with self.transaction():
            self._db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (ns, msgpack.packb(value)))

    def close(self) -> None:
        self._db.close()
