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
CREATE INDEX IF NOT EXISTS pages_by_parent ON pages(cow_parent);
CREATE TABLE IF NOT EXISTS refs (
  ns TEXT NOT NULL,
  page INTEGER NOT NULL REFERENCES pages(id),
  cold INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (ns, page)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS refs_by_page ON refs(page);
CREATE TABLE IF NOT EXISTS edges (
  derived INTEGER NOT NULL,
  source INTEGER NOT NULL,
  PRIMARY KEY (derived, source)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS edges_by_source ON edges(source);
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
        sources: dict[int, list[int]] = {}
        for derived, source in self._db.execute("SELECT derived, source FROM edges ORDER BY derived, source"):
            sources.setdefault(derived, []).append(source)
        for row in self._db.execute(
            "SELECT id, epoch, last_access, refcount, cow_parent, body FROM pages ORDER BY id"
        ).fetchall():
            self._load(tuple(sources.get(row[0], ())), *row)

    def _load(
        self,
        sources: tuple[int, ...],
        page_id: int,
        epoch: int,
        last_access: int,
        refcount: int,
        cow_parent: int | None,
        body: bytes,
    ) -> None:
        page = make_page(page_id, epoch, unpack(body), sources)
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

    def insert(
        self, ns: str, epoch: int, body: Body, sources: tuple[int, ...] = (), cow_parent: int | None = None
    ) -> Page:
        """Store a new page that only ``ns`` refers to; ``sources`` are the pages it is derived from."""
        sources = tuple(sorted(set(sources)))
        with self.transaction():
            cursor = self._db.execute(
                "INSERT INTO pages (kind, epoch, created, tokens, last_access, refcount, cow_parent, body)"
                " VALUES (?, ?, ?, 0, ?, 1, ?, x'')",
                (body.kind, epoch, body.created, body.created, cow_parent),
            )
            assert cursor.lastrowid is not None
            page = make_page(cursor.lastrowid, epoch, body, sources)
            page.cow_parent = cow_parent
            self._db.execute(
                "UPDATE pages SET tokens = ?, body = ? WHERE id = ?", (page.tokens, pack(body), page.id)
            )
            self._db.execute("INSERT INTO refs (ns, page) VALUES (?, ?)", (ns, page.id))
            self._db.executemany("INSERT INTO edges VALUES (?, ?)", [(page.id, s) for s in sources])
        self.pages[page.id] = page
        return page

    def descendants(self, page_ids: Iterable[int]) -> set[int]:
        """Every page derived from ``page_ids``, directly or not."""
        found: set[int] = set()
        todo = list(page_ids)
        while todo:
            for (derived,) in self._db.execute("SELECT derived FROM edges WHERE source = ?", (todo.pop(),)):
                if derived not in found:
                    found.add(derived)
                    todo.append(derived)
        return found

    def share(self, ns: str, child: str) -> None:
        """Give ``child`` a copy of the page table of ``ns``. No page is copied."""
        with self.transaction():
            self._db.execute("INSERT INTO refs SELECT ?, page, cold FROM refs WHERE ns = ?", (child, ns))
            self._db.execute(
                'INSERT INTO epochs SELECT ?, id, start, "end", summary_page FROM epochs WHERE ns = ?',
                (child, ns),
            )
            self._db.execute(
                "UPDATE pages SET refcount = refcount + 1 WHERE id IN (SELECT page FROM refs WHERE ns = ?)",
                (ns,),
            )
        for page_id in self.refs(ns):
            self.pages[page_id].refcount += 1

    def release(self, ns: str, page_ids: Iterable[int]) -> set[int]:
        """Drop pages and everything derived from them from ``ns``. Unreferenced pages are deleted."""
        roots = set(page_ids)
        gone = (roots | self.descendants(roots)) & self.refs(ns).keys()
        with self.transaction():
            self._db.executemany("DELETE FROM refs WHERE ns = ? AND page = ?", [(ns, p) for p in gone])
            self._db.executemany(
                "UPDATE pages SET refcount = refcount - 1 WHERE id = ?", [(p,) for p in gone]
            )
            for page_id in gone:
                self.pages[page_id].refcount -= 1
            self._free([p for p in gone if self.pages[p].refcount == 0])
        return gone

    def _free(self, page_ids: list[int]) -> None:
        for page_id in page_ids:
            page = self.pages.pop(page_id)
            # Copies of a deleted page now descend from the page it was itself a copy of.
            for (copy,) in self._db.execute(
                "SELECT id FROM pages WHERE cow_parent = ?", (page_id,)
            ).fetchall():
                self._db.execute("UPDATE pages SET cow_parent = ? WHERE id = ?", (page.cow_parent, copy))
                if copy in self.pages:
                    self.pages[copy].cow_parent = page.cow_parent
            self._db.execute("DELETE FROM edges WHERE derived = ?", (page_id,))
            self._db.execute("DELETE FROM pages WHERE id = ?", (page_id,))

    def epochs(self, ns: str) -> dict[int, int | None]:
        """Consolidated epochs of ``ns``, each with its overview page."""
        rows = self._db.execute("SELECT id, summary_page FROM epochs WHERE ns = ? ORDER BY id", (ns,))
        return dict(rows.fetchall())

    def set_epoch(self, ns: str, epoch: int, span: tuple[int, int], summary_page: int | None) -> None:
        with self.transaction():
            self._db.execute(
                "INSERT OR REPLACE INTO epochs VALUES (?, ?, ?, ?, ?)", (ns, epoch, *span, summary_page)
            )

    def reopen_epochs(self, ns: str, epochs: Iterable[int]) -> None:
        """Forget that these epochs were consolidated, so that the next sleep does them again."""
        with self.transaction():
            self._db.executemany("DELETE FROM epochs WHERE ns = ? AND id = ?", [(ns, e) for e in epochs])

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
