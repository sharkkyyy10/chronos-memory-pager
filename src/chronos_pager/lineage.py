"""Keys that follow lineage: a derived page opens only with a key from every page it was derived from.

The key of a derived page is the XOR of one random share per source. Each share is stored encrypted
("wrapped") under a key that belongs to that source. With one source key gone, one share is gone, and the
remaining shares say nothing at all about the page key. A derived page can itself be a source, so this holds
along whole chains.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from cryptography.exceptions import InvalidTag

from chronos_pager.keys import decrypt, encrypt, new_key, subkey


def _xor(a: bytes, b: bytes) -> bytes:
    return (int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(len(a), "big")


def split(key: bytes, count: int) -> list[bytes]:
    """``count`` shares, all of which are needed to get ``key`` back."""
    shares = [new_key() for _ in range(count - 1)]
    last = key
    for share in shares:
        last = _xor(last, share)
    return [*shares, last]


def join(shares: Sequence[bytes]) -> bytes:
    key = bytes(len(shares[0]))
    for share in shares:
        key = _xor(key, share)
    return key


def _label(derived: int, source: int) -> str:
    return f"wrap {derived} {source}"


def wrap_key(key: bytes, derived: int, source_keys: Mapping[int, bytes]) -> dict[int, bytes]:
    """One wrap per source of ``derived``."""
    shares = split(key, len(source_keys))
    return {
        source: encrypt(subkey(source_key, "wrap"), share, _label(derived, source))
        for (source, source_key), share in zip(source_keys.items(), shares, strict=True)
    }


def unwrap_key(
    derived: int, sources: Sequence[int], wraps: Mapping[int, bytes], key_of: Callable[[int], bytes | None]
) -> bytes | None:
    """The key of ``derived``, or None unless every source still has its key and its wrap."""
    shares = []
    for source in sources:
        source_key = key_of(source)
        if source_key is None or source not in wraps:
            return None
        shares.append(decrypt(subkey(source_key, "wrap"), wraps[source], _label(derived, source)))
    return join(shares) if shares else None


def seal(key: bytes, page_id: int, body: bytes) -> bytes:
    return encrypt(subkey(key, "page"), body, f"page {page_id}")


def unseal(key: bytes, page_id: int, blob: bytes) -> bytes:
    return decrypt(subkey(key, "page"), blob, f"page {page_id}")


def opens(key: bytes, page_id: int, blob: bytes) -> bool:
    """Whether ``key`` decrypts a page, used as a page key or directly."""
    for candidate in (subkey(key, "page"), subkey(key, "wrap"), key):
        try:
            decrypt(candidate, blob, f"page {page_id}")
        except InvalidTag:
            continue
        return True
    return False
