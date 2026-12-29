"""SQLite storage for encrypted pages, their lineage and per-namespace state.

The database shows ids, kinds, times, token counts and who derives from whom. Text, names and values are
encrypted.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Final

import msgpack

from chronos_pager.keys import Vault, VaultError, new_key
from chronos_pager.lineage import opens, seal, unseal, unwrap_key, wrap_key
from chronos_pager.pages import Body, Page, make_page, pack, unpack
from chronos_pager.receipts import GENESIS, Receipt, Verdict, chain_is_intact, issue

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
  erased INTEGER NOT NULL DEFAULT 0,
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
CREATE TABLE IF NOT EXISTS wraps (
  derived INTEGER NOT NULL,
  source INTEGER NOT NULL,
  blob BLOB NOT NULL,
  PRIMARY KEY (derived, source)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS wraps_by_source ON wraps(source);
CREATE TABLE IF NOT EXISTS receipts (
  seq INTEGER PRIMARY KEY,
  prev TEXT NOT NULL,
  pages TEXT NOT NULL,
  wraps TEXT NOT NULL,
  t INTEGER NOT NULL,
  hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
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

    def __init__(self, path: str | Path, durable: bool = True) -> None:
        """Open or create a database and its key file (``<path>.vault``).

        ``durable=False`` does not wait for the disk after each new key. A power cut may then cost recent
        pages.
        """
        self.path = str(path)
        self._db = sqlite3.connect(self.path, isolation_level=None)
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA synchronous = NORMAL")
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.execute("PRAGMA secure_delete = ON")
        self._db.executescript(SCHEMA)
        self._depth = 0
        self._doomed: list[int] = []
        """Keys to destroy once the current transaction is safely stored."""
        self._keys: dict[int, bytes] = {}
        self._listeners: list[Callable[[dict[int, Page]], None]] = []
        try:
            self.vault = self._open_vault(durable)
        except BaseException:
            self._db.close()
            raise
        self.pages: dict[int, Page] = {}
        self._reload()
        self._finish_erasures()

    def _open_vault(self, durable: bool) -> Vault:
        known = self._db.execute("SELECT value FROM meta WHERE key = 'vault'").fetchone()
        path = None if self.path == ":memory:" else Path(self.path + ".vault")
        vault = Vault(path, create=known is None, durable=durable)
        if known is None:
            self._db.execute("INSERT INTO meta VALUES ('vault', ?)", (vault.identity,))
        elif known[0] != vault.identity:
            vault.close()
            raise VaultError(f"{path} belongs to another database")
        return vault

    def _finish_erasures(self) -> None:
        """Complete what a crash interrupted, or repeat it on a restored backup: destroyed keys decide."""
        lost = {p for (p,) in self._db.execute("SELECT id FROM pages WHERE erased = 0")} - self.pages.keys()
        destroyed = {p for p in lost if self.vault.is_destroyed(p)}
        if destroyed:
            self._bury(destroyed, max((p.created for p in self.pages.values()), default=0))
            lost -= destroyed | self.descendants(destroyed)
        if lost:
            self.close()
            raise VaultError(f"no key for pages {sorted(lost)[:5]}; is the key file older than the database?")

    def _key_of(self, page_id: int, sources: tuple[int, ...]) -> bytes | None:
        if not sources:
            return self.vault.get(page_id)
        rows = self._db.execute("SELECT source, blob FROM wraps WHERE derived = ?", (page_id,))
        return unwrap_key(page_id, sources, dict(rows.fetchall()), self._keys.get)

    def _reload(self) -> None:
        self.pages.clear()
        self._keys.clear()
        sources: dict[int, list[int]] = {}
        for derived, source in self._db.execute("SELECT derived, source FROM edges ORDER BY derived, source"):
            sources.setdefault(derived, []).append(source)
        for row in self._db.execute(
            "SELECT id, epoch, last_access, refcount, cow_parent, body FROM pages WHERE erased = 0"
            " ORDER BY id"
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
        # Sources always have smaller ids, so their keys are known by now.
        key = self._key_of(page_id, sources)
        if key is None:
            return
        self._keys[page_id] = key
        page = make_page(page_id, epoch, unpack(unseal(key, page_id, body)), sources)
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
                self._doomed.clear()
                self._reload()
            raise
        self._depth -= 1
        if self._depth == 0:
            self._db.execute("COMMIT")
            if self._doomed:
                self.vault.destroy(self._doomed)
                self._doomed.clear()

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
            key = new_key()
            if sources:
                wraps = wrap_key(key, page.id, {s: self._keys[s] for s in sources})
                self._db.executemany(
                    "INSERT INTO wraps VALUES (?, ?, ?)", [(page.id, s, blob) for s, blob in wraps.items()]
                )
            else:
                self.vault.put(page.id, key)
            self._db.execute(
                "UPDATE pages SET tokens = ?, body = ? WHERE id = ?",
                (page.tokens, seal(key, page.id, pack(body)), page.id),
            )
            self._db.execute("INSERT INTO refs (ns, page) VALUES (?, ?)", (ns, page.id))
            self._db.executemany("INSERT INTO edges VALUES (?, ?)", [(page.id, s) for s in sources])
        self._keys[page.id] = key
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

    def share(self, ns: str, child: str, skip: Iterable[int] = ()) -> None:
        """Give ``child`` a copy of the page table of ``ns``, except for ``skip``. No page is copied."""
        left_out = set(skip)
        shared = [(page, cold) for page, cold in self.refs(ns).items() if page not in left_out]
        with self.transaction():
            self._db.executemany("INSERT INTO refs VALUES (?, ?, ?)", [(child, p, int(c)) for p, c in shared])
            self._db.execute(
                'INSERT INTO epochs SELECT ?, id, start, "end", summary_page FROM epochs WHERE ns = ?',
                (child, ns),
            )
            self._db.executemany(
                "UPDATE pages SET refcount = refcount + 1 WHERE id = ?", [(page,) for page, _ in shared]
            )
        for page_id, _ in shared:
            self.pages[page_id].refcount += 1

    def drop(self, ns: str) -> None:
        """Delete a namespace. Pages that others share stay."""
        with self.transaction():
            self.release(ns, self.refs(ns))
            self._db.execute("DELETE FROM epochs WHERE ns = ?", (ns,))
            self._db.execute("DELETE FROM state WHERE ns = ?", (ns,))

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
            self._keys.pop(page_id, None)
            if not page.derived:
                self._doomed.append(page_id)
            self._db.execute("DELETE FROM edges WHERE derived = ?", (page_id,))
            self._db.execute("DELETE FROM wraps WHERE derived = ?", (page_id,))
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
        return [
            ns for (ns,) in self._db.execute("SELECT ns FROM refs UNION SELECT ns FROM state ORDER BY ns")
        ]

    def get_state(self, ns: str) -> dict[str, Any] | None:
        row = self._db.execute("SELECT value FROM state WHERE ns = ?", (ns,)).fetchone()
        return None if row is None else msgpack.unpackb(row[0], strict_map_key=False)

    def put_state(self, ns: str, value: dict[str, Any]) -> None:
        with self.transaction():
            self._db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (ns, msgpack.packb(value)))

    # -- erasing ---------------------------------------------------------------------------------------------

    def on_erase(self, listener: Callable[[dict[int, Page]], None]) -> None:
        """Call ``listener`` with the erased pages, so that it can drop what it holds in memory."""
        self._listeners.append(listener)

    def copies(self, page_ids: Iterable[int]) -> set[int]:
        """``page_ids`` and all copy-on-write copies made of them."""
        found = set(page_ids)
        todo = list(found)
        while todo:
            for (copy,) in self._db.execute("SELECT id FROM pages WHERE cow_parent = ?", (todo.pop(),)):
                if copy not in found:
                    found.add(copy)
                    todo.append(copy)
        return found

    def erase(self, page_ids: Iterable[int], t: int) -> Receipt:
        """Destroy the keys of written pages in every namespace. Nothing derived from them can be read again.

        The keys go first. If the process dies right after that, the next start finishes the paperwork.
        """
        if self._depth:
            raise RuntimeError("an erasure cannot be part of a transaction")
        wanted = set(page_ids)
        for page_id in sorted(wanted):
            if page_id not in self.pages:
                raise KeyError(page_id)
            if self.pages[page_id].derived:
                raise ValueError(f"page {page_id} is derived; erase its sources")
        if not wanted:
            raise ValueError("nothing to erase")
        roots = self.copies(wanted)
        # Copies first: if this is interrupted, the page itself is still there and can be erased again.
        self.vault.destroy(sorted(roots, reverse=True))
        return self._bury(roots, t)

    def _bury(self, roots: set[int], t: int) -> Receipt:
        """Record an erasure whose keys are already destroyed. The ciphertext stays; it is noise now."""
        every = {p for (p,) in self._db.execute("SELECT id FROM pages WHERE erased = 0")}
        gone = (roots | self.descendants(roots)) & every
        with self.transaction():
            ids = [(p,) for p in sorted(gone)]
            wraps: set[tuple[int, int]] = set()
            for page_id in sorted(gone):
                wraps.update(
                    self._db.execute(
                        "SELECT derived, source FROM wraps WHERE derived = ? OR source = ?",
                        (page_id, page_id),
                    ).fetchall()
                )
            self._db.executemany("DELETE FROM wraps WHERE derived = ? AND source = ?", sorted(wraps))
            self._db.executemany(
                "DELETE FROM epochs WHERE (ns, id) IN (SELECT r.ns, p.epoch FROM refs r JOIN pages p"
                " ON p.id = r.page WHERE p.id = ?)",
                ids,
            )
            self._db.executemany("DELETE FROM refs WHERE page = ?", ids)
            self._db.executemany("UPDATE pages SET erased = 1, refcount = 0 WHERE id = ?", ids)
            receipts = self.receipts()
            receipt = issue(receipts[-1].hash if receipts else GENESIS, gone, wraps, t)
            self._db.execute(
                "INSERT INTO receipts (prev, pages, wraps, t, hash) VALUES (?, ?, ?, ?, ?)",
                (receipt.prev, json.dumps(receipt.pages), json.dumps(receipt.wraps), t, receipt.hash),
            )
        pages = {p: self.pages.pop(p) for p in gone if p in self.pages}
        for page_id in gone:
            self._keys.pop(page_id, None)
        for listener in self._listeners:
            listener(pages)
        return receipt

    def receipts(self) -> list[Receipt]:
        rows = self._db.execute("SELECT prev, pages, wraps, t, hash FROM receipts ORDER BY seq").fetchall()
        return [
            Receipt(prev, tuple(json.loads(pages)), tuple((d, s) for d, s in json.loads(wraps)), t, value)
            for prev, pages, wraps, t, value in rows
        ]

    def verify_erasure(self, page_id: int) -> Verdict:
        """Try every key that still exists on every page derived from ``page_id``, and check the paperwork."""
        problems = []
        receipts = self.receipts()
        if not chain_is_intact(receipts):
            problems.append("the receipt chain is broken")
        if not any(page_id in r.pages for r in receipts):
            problems.append(f"no receipt mentions page {page_id}")
        copies = self.copies([page_id])
        gone = sorted(copies | self.descendants(copies))
        keys = {*self.vault.live_keys(), *self._keys.values()}
        for p in gone:
            row = self._db.execute("SELECT body FROM pages WHERE id = ?", (p,)).fetchone()
            if row is None:
                if p == page_id:
                    problems.append(f"page {p} does not exist")
                continue
            if self._db.execute("SELECT 1 FROM refs WHERE page = ?", (p,)).fetchone():
                problems.append(f"page {p} is still in use")
            if self._db.execute("SELECT 1 FROM wraps WHERE derived = ? OR source = ?", (p, p)).fetchone():
                problems.append(f"page {p} still has key wraps")
            if any(opens(key, p, row[0]) for key in keys):
                problems.append(f"page {p} can still be decrypted")
        return Verdict(page_id, tuple(gone), len(keys), tuple(problems))

    def close(self) -> None:
        self.vault.close()
        self._db.close()
