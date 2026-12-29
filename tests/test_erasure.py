import shutil
import sqlite3
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag
from hypothesis import given, settings
from hypothesis import strategies as st

from chronos_pager.api import Config, Pager
from chronos_pager.keys import Vault, VaultError, decrypt, encrypt, new_key
from chronos_pager.lineage import join, split, unwrap_key, wrap_key
from chronos_pager.pages import Body, pack
from chronos_pager.receipts import GENESIS, chain_is_intact, issue
from chronos_pager.store import Store

SMALL = Config(epoch_steps=10, sleep_after=0, context_budget_tokens=200, min_lines=3)
SECRET = "zanzibar-4821"


def body(text: str) -> Body:
    return Body("event", text, ("Ana",), 0)


def diary(path: str | Path = ":memory:") -> tuple[Pager, int]:
    """A consolidated memory, and the id of a secret page that found its way into two layers of summaries."""
    pager = Pager(path, config=SMALL)
    for i in range(3):
        pager.write(f"Bo fixed bike {i}.", entities=["Bo"], t=i)
    pager.write("Ana saw a crow.", entities=["Ana"], t=3)
    secret = pager.write(f"Ana's password is {SECRET}.", "fact", ["Ana"], 4, "password", SECRET)
    pager.write("Ana saw a jay.", entities=["Ana"], t=5)
    pager.write("Ana saw a wren.", entities=["Ana"], t=6)
    pager.idle(20)
    return pager, secret.id


def readable(pager: Pager) -> str:
    return "\n".join(p.text for p in pager.pages)


# -- keys ----------------------------------------------------------------------------------------------------


@given(st.binary(min_size=32, max_size=32), st.integers(1, 9))
def test_all_shares_are_needed(key: bytes, count: int) -> None:
    shares = split(key, count)
    assert join(shares) == key
    if count > 1:
        assert join(shares[1:]) != key


def test_wraps_need_every_source() -> None:
    key, sources = new_key(), {1: new_key(), 2: new_key(), 3: new_key()}
    wraps = wrap_key(key, 9, sources)
    assert unwrap_key(9, (1, 2, 3), wraps, sources.get) == key
    assert unwrap_key(9, (1, 2, 3), wraps, {1: sources[1], 2: sources[2]}.get) is None
    assert unwrap_key(9, (1, 2, 3), {1: wraps[1], 2: wraps[2]}, sources.get) is None
    with pytest.raises(InvalidTag):
        unwrap_key(8, (1, 2, 3), wraps, sources.get)  # a wrap cannot be moved to another page


def test_encryption_is_authenticated() -> None:
    key = new_key()
    blob = encrypt(key, b"hello", "page 1")
    assert decrypt(key, blob, "page 1") == b"hello"
    for bad in (blob[:-1] + bytes([blob[-1] ^ 1]), blob[:20]):
        with pytest.raises(InvalidTag):
            decrypt(key, bad, "page 1")
    with pytest.raises(InvalidTag):
        decrypt(key, blob, "page 2")


# -- erasure over random lineages ----------------------------------------------------------------------------

dags = st.lists(st.sets(st.integers(0, 40), max_size=4), min_size=1, max_size=25)


@settings(max_examples=150, deadline=None)
@given(dags, st.data())
def test_erasing_reaches_exactly_the_descendants(shape: list[set[int]], data: st.DataObject) -> None:
    store = Store(":memory:")
    parents: dict[int, set[int]] = {}
    ids: list[int] = []
    for i, wanted in enumerate(shape):
        sources = {ids[j] for j in wanted if j < i}
        page = store.insert("main", 0, body(f"note {i}"), tuple(sources))
        ids.append(page.id)
        parents[page.id] = sources
    roots = [i for i in ids if not parents[i]]
    chosen = data.draw(st.sets(st.sampled_from(roots), min_size=1))
    doomed = set(chosen)
    for i in ids:  # sources come first
        if parents[i] & doomed:
            doomed.add(i)

    blobs = dict(store._db.execute("SELECT id, body FROM pages").fetchall())
    receipt = store.erase(chosen, 7)
    assert set(receipt.pages) == doomed
    assert set(store.pages) == set(ids) - doomed
    # What survives can be decrypted again from the stored keys and wraps alone; what is gone cannot.
    store._reload()
    assert set(store.pages) == set(ids) - doomed
    assert [store.pages[i].text for i in sorted(store.pages)] == [
        f"note {n}" for n, i in enumerate(ids) if i not in doomed
    ]
    for i in chosen:
        verdict = store.verify_erasure(i)
        assert verdict.ok, verdict.problems
        assert blobs[i] == store._db.execute("SELECT body FROM pages WHERE id = ?", (i,)).fetchone()[0]
    if set(ids) - doomed:
        assert not store.verify_erasure(min(set(ids) - doomed)).ok


# -- the whole pager -----------------------------------------------------------------------------------------


def test_erasing_a_fact_silences_its_summaries_and_sleep_brings_them_back_without_it() -> None:
    pager, secret = diary()
    before = [p for p in pager.pages if p.derived]
    assert sum(SECRET in p.text for p in before) >= 1
    receipt = pager.erase([secret])
    assert len(receipt.pages) == 3  # the fact, Ana's summary and the overview
    assert SECRET not in readable(pager)
    assert SECRET not in pager.resident().text()
    assert "Bo, steps" in readable(pager)

    assert pager.idle(20) == [0]
    after = [p for p in pager.pages if p.derived]
    assert len(after) == len(before)
    assert "Ana saw a wren." in "".join(p.text for p in after)
    assert SECRET not in readable(pager)
    assert pager.store.verify_erasure(secret).ok
    for _ in range(3):
        assert SECRET not in pager.step("What is Ana's password?", 0.99, 21).text()


def test_erasing_the_current_value_brings_the_former_one_back() -> None:
    pager = Pager(":memory:", config=SMALL)
    old = pager.write("Ana's tea is mint.", "fact", ["Ana"], 0, "tea", "mint")
    new = pager.write("Ana's tea is chai.", "fact", ["Ana"], 1, "tea", "chai")
    assert not pager.is_current(old)
    pager.erase([new.id])
    assert pager.is_current(old)
    assert old.id in pager._hot


def test_erasure_reaches_every_fork_and_every_copy() -> None:
    pager, secret = diary()
    child = pager.fork("child")
    grandchild = child.fork("grandchild")
    copy = child.update(secret, f"Ana's old password was {SECRET}.")
    child.idle(20)
    pager.erase([secret])
    for p in (pager, child, grandchild):
        assert SECRET not in readable(p)
        assert SECRET not in p.resident().text()
        assert {i for i in p.store.refs(p.namespace) if i not in p.store.pages} == set()
    assert pager.store.verify_erasure(secret).ok
    assert copy.id in pager.store.verify_erasure(secret).pages


def test_erasing_a_copy_spares_the_original() -> None:
    pager, secret = diary()
    child = pager.fork("child")
    copy = child.update(secret, "Ana has no password.")
    child.erase([copy.id])
    assert SECRET in readable(pager)


def test_only_written_pages_of_this_namespace_can_be_erased() -> None:
    pager, secret = diary()
    derived = next(p for p in pager.pages if p.derived)
    with pytest.raises(ValueError, match="sources"):
        pager.erase([derived.id])
    with pytest.raises(ValueError, match="nothing"):
        pager.erase([])
    with pytest.raises(KeyError):
        Pager(pager.store, "other", config=SMALL).erase([secret])
    with pytest.raises(RuntimeError), pager.store.transaction():
        pager.store.erase([secret], 0)
    assert SECRET in readable(pager)


# -- files ---------------------------------------------------------------------------------------------------


def files(path: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in path.parent.glob(path.name + "*")}


def test_no_file_holds_plaintext_or_a_destroyed_key(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    pager, secret = diary(path)
    key = pager.store.vault.get(secret)
    page_key = pager.store._keys[pager.store.pages[secret].id]
    summary_keys = [pager.store._keys[i] for i in pager.store.descendants([secret])]
    assert key is not None
    assert key in files(path)["m.db.vault"]
    plain = pack(pager.store.pages[secret].body)
    pager.erase([secret])
    pager.idle(20)
    for name, data in files(path).items():  # with the write-ahead log still in place
        for needle in (SECRET.encode(), b"password", b"Ana", plain, key, page_key, *summary_keys):
            assert needle not in data, name
    pager.close()
    for name, data in files(path).items():
        for needle in (SECRET.encode(), key, *summary_keys):
            assert needle not in data, name


def test_the_scan_does_find_text_in_an_ordinary_database(tmp_path: Path) -> None:
    db = sqlite3.connect(tmp_path / "plain.db")
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("CREATE TABLE pages (body TEXT)")
    db.execute("INSERT INTO pages VALUES (?)", (f"Ana's password is {SECRET}.",))
    db.commit()
    db.execute("DELETE FROM pages")
    db.commit()
    assert any(SECRET.encode() in data for data in files(tmp_path / "plain.db").values())
    db.close()


def test_a_restored_backup_cannot_bring_erased_pages_back(tmp_path: Path) -> None:
    path, backup = tmp_path / "m.db", tmp_path / "backup.db"
    pager, secret = diary(path)
    copy = sqlite3.connect(backup)
    pager.store._db.backup(copy)
    copy.close()
    pager.erase([secret])
    pager.close()

    path.unlink()
    shutil.copy(backup, path)
    restored = Pager(path, config=SMALL)
    assert SECRET not in readable(restored)
    assert "Bo, steps" in readable(restored)
    assert restored.store.verify_erasure(secret).ok
    assert chain_is_intact(restored.store.receipts())
    restored.idle(20)
    assert "Ana saw a wren." in readable(restored)
    restored.close()


def test_a_crash_after_the_keys_are_gone_is_finished_on_the_next_start(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    pager, secret = diary(path)
    pager.store.vault.destroy([secret])
    pager.close()
    again = Pager(path, config=SMALL)
    assert SECRET not in readable(again)
    assert again.store.verify_erasure(secret).ok
    assert again.idle(20) == [0]
    again.close()


def test_editing_destroys_the_key_of_the_old_version(tmp_path: Path) -> None:
    pager, secret = diary(tmp_path / "m.db")
    key = pager.store.vault.get(secret)
    pager.update(secret, "Ana has no password.", "none")
    assert pager.store.vault.is_destroyed(secret)
    assert key is not None
    assert key not in files(tmp_path / "m.db")["m.db.vault"]
    pager.close()


def test_key_files_are_checked(tmp_path: Path) -> None:
    path, vault = tmp_path / "m.db", tmp_path / "m.db.vault"
    pager, _ = diary(path)
    assert vault.stat().st_mode & 0o077 == 0
    with pytest.raises(VaultError, match="already open"):
        Store(path)
    early = tmp_path / "early"
    early.write_bytes(vault.read_bytes()[: 32 * 3])
    pager.close()

    kept = tmp_path / "kept"
    vault.rename(kept)
    with pytest.raises(VaultError, match="missing"):
        Store(path)
    Store(tmp_path / "other.db").close()
    shutil.copy(tmp_path / "other.db.vault", vault)
    with pytest.raises(VaultError, match="another database"):
        Store(path)
    shutil.copy(early, vault)
    with pytest.raises(VaultError, match="older"):
        Store(path)
    vault.write_bytes(b"x")
    with pytest.raises(VaultError, match="not a key file"):
        Store(path)
    shutil.copy(kept, vault)
    Store(path).close()
    path.unlink()
    with pytest.raises(VaultError, match="holds the keys"):
        Store(path)


def test_vault_slots() -> None:
    vault = Vault(None, create=True)
    vault.put(3, b"k" * 32)
    assert vault.get(3) == b"k" * 32
    assert vault.get(1) is None
    assert vault.get(99) is None
    assert vault.live_keys() == [b"k" * 32]
    vault.destroy([3])
    assert vault.get(3) is None
    assert vault.is_destroyed(3)
    assert not vault.is_destroyed(1)


# -- receipts ------------------------------------------------------------------------------------------------


def test_receipts_chain_and_tampering_shows() -> None:
    pager, secret = diary()
    first = pager.erase([secret])
    second = pager.erase([pager.pages[0].id])
    chain = pager.store.receipts()
    assert chain == [first, second]
    assert first.prev == GENESIS
    assert second.prev == first.hash
    assert chain_is_intact(chain, second.hash)
    assert not chain_is_intact(chain[:1], second.hash)
    assert not chain_is_intact(chain[1:])
    assert not chain_is_intact([second, first])
    assert pager.store.verify_erasure(secret).ok
    for change in ("t = t + 1", "pages = '[]'", "wraps = '[]'", "prev = hash"):
        pager.store._db.execute("SAVEPOINT s")
        pager.store._db.execute(f"UPDATE receipts SET {change} WHERE seq = 1")
        assert not chain_is_intact(pager.store.receipts()), change
        assert "chain" in pager.store.verify_erasure(secret).problems[0]
        pager.store._db.execute("ROLLBACK TO s")
    assert issue(GENESIS, [1, 23], [], 0).hash != issue(GENESIS, [12, 3], [], 0).hash


def test_verification_notices_a_key_that_came_back() -> None:
    pager, secret = diary()
    key = pager.store.vault.get(secret)
    assert key is not None
    pager.erase([secret])
    pager.store.vault.put(secret, key)
    verdict = pager.store.verify_erasure(secret)
    assert verdict.problems == (f"page {secret} can still be decrypted",)
    assert not pager.store.verify_erasure(999).ok


def test_the_command_line_erases_and_verifies(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from chronos_pager.cli import app

    pager, secret = diary(tmp_path / "m.db")
    derived = next(p.id for p in pager.pages if p.derived)
    pager.close()

    def call(*args: str) -> tuple[int, str]:
        result = CliRunner().invoke(app, [*args, "--db", str(tmp_path / "m.db")])
        return result.exit_code, result.output

    assert call("verify-erasure", str(secret))[0] == 1
    assert call("erase", str(derived)) == (
        1,
        f"nothing erased: page {derived} is derived; erase its sources\n",
    )
    code, output = call("erase", str(secret))
    assert code == 0
    assert "receipt" in output
    code, output = call("verify-erasure", str(secret))
    assert (code, output[:2]) == (0, "OK")
    assert CliRunner().invoke(app, ["erase", "1", "--db", str(tmp_path / "none.db")]).exit_code == 2
