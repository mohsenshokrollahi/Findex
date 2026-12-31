"""Envelope-encrypted SecretStore in PostgreSQL (R19.5-19.7, R7.6).

Each secret has its own random data key (DEK) encrypted by the key-encryption key (KEK). The KEK comes from a
file or a KMS callable and is never stored in the database.
"""
import os
import time
from collections.abc import Callable
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import Connection, text

from enterprise_search.common.db.session import Database
from enterprise_search.common.errors import NotFound
from enterprise_search.common.ports.types import SecretMeta

MASK = "*" * 8
READ_TTL_SECONDS = 30.0


def mask_credential(_value: object = None) -> str:
    """Fixed-length mask: reveals neither the value nor its length (R7.6)."""
    return MASK


def load_kek_from_file(path: str | Path) -> bytes:
    key = Path(path).read_bytes()
    if len(key) != 32 and len(key.strip()) == 64:  # hex text, perhaps with a newline; raw keys keep every byte
        key = bytes.fromhex(key.strip().decode())
    if len(key) != 32:
        raise ValueError("KEK must be 32 bytes (raw or 64 hex characters)")
    return key


def _seal(key: bytes, data: bytes, ref: str) -> bytes:
    """`ref` is authenticated, so a stored value cannot be moved to another name."""
    nonce = os.urandom(12)
    return nonce + AESGCM(key).encrypt(nonce, data, ref.encode())


def _open(key: bytes, blob: bytes, ref: str) -> bytes:
    return AESGCM(key).decrypt(blob[:12], blob[12:], ref.encode())


class PostgresSecretStore:
    def __init__(self, db: Database, kek: bytes | Callable[[], bytes], *,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.db = db
        self._kek = kek
        self._clock = clock
        self._cache: dict[str, tuple[float, str]] = {}

    def _key(self) -> bytes:
        return self._kek() if callable(self._kek) else self._kek

    def _encrypt(self, ref: str, value: str) -> tuple[bytes, bytes]:
        dek = os.urandom(32)
        return _seal(self._key(), dek, ref), _seal(dek, value.encode(), ref)

    def _decrypt(self, ref: str, wrapped: bytes, ct: bytes) -> str:
        return _open(_open(self._key(), wrapped, ref), ct, ref).decode()

    # --- port -----------------------------------------------------------------------------------
    def get(self, ref: str) -> str:
        """Cached for up to 30 seconds so a rotation is visible within that time (R19.7)."""
        hit = self._cache.get(ref)
        if hit and self._clock() - hit[0] < READ_TTL_SECONDS:
            return hit[1]
        with self.db.transaction() as conn:
            row = conn.execute(text("SELECT wrapped_dek, ciphertext, prev_wrapped_dek, prev_ciphertext FROM secret "
                                    "WHERE ref = :r"), {"r": ref}).one_or_none()
        if row is None:
            raise NotFound(f"Secret {ref!r} not found")
        try:
            value = self._decrypt(ref, row.wrapped_dek, row.ciphertext)
        except Exception:
            if row.prev_ciphertext is None:
                raise
            value = self._decrypt(ref, row.prev_wrapped_dek, row.prev_ciphertext)  # fall back after a failed rotation
        self._cache[ref] = (self._clock(), value)
        return value

    def put(self, ref: str, value: str) -> SecretMeta:
        with self.db.transaction() as conn:
            return self.put_in(conn, ref, value)

    def put_in(self, conn: Connection, ref: str, value: str) -> SecretMeta:
        """Store inside the caller's transaction (used by the settings save)."""
        wrapped, ct = self._encrypt(ref, value)
        row = conn.execute(text("""INSERT INTO secret (ref, wrapped_dek, ciphertext) VALUES (:r, :w, :c)
                                   ON CONFLICT (ref) DO UPDATE SET wrapped_dek = EXCLUDED.wrapped_dek,
                                       ciphertext = EXCLUDED.ciphertext, version = secret.version + 1
                                   RETURNING version"""), {"r": ref, "w": wrapped, "c": ct}).one()
        self._cache.pop(ref, None)
        return SecretMeta(ref, row.version)

    def rotate(self, ref: str, new_value: str) -> SecretMeta:
        """Keep the previous value alongside the new one; on any failure the old value stays current."""
        try:
            wrapped, ct = self._encrypt(ref, new_value)
            with self.db.transaction() as conn:
                row = conn.execute(text("""UPDATE secret SET prev_wrapped_dek = wrapped_dek,
                                           prev_ciphertext = ciphertext, wrapped_dek = :w, ciphertext = :c,
                                           version = version + 1, rotated_at = now()
                                           WHERE ref = :r RETURNING version, rotated_at"""),
                                   {"r": ref, "w": wrapped, "c": ct}).one_or_none()
            if row is None:
                raise NotFound(f"Secret {ref!r} not found")
            return SecretMeta(ref, row.version, row.rotated_at)
        finally:
            self._cache.pop(ref, None)
