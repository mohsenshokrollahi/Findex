import base64
import hashlib
import hmac
import struct
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from enterprise_search.common.errors import ValidationFailed

MIN_LEN, MAX_LEN = 12, 128
_hasher = PasswordHasher()  # Argon2id with a per-hash random salt


def validate_password(pw: str) -> None:
    if not MIN_LEN <= len(pw) <= MAX_LEN:
        raise ValidationFailed(f"Password must be {MIN_LEN} to {MAX_LEN} characters",
                               details=[{"field": "password", "reason": "length"}])


def hash_password(pw: str) -> str:
    validate_password(pw)
    return _hasher.hash(pw)


def verify_password(stored: str, pw: str) -> bool:
    try:
        return _hasher.verify(stored, pw)
    except (VerificationError, InvalidHashError):
        return False


DUMMY_HASH = _hasher.hash("dummy-password-for-timing")


# --- TOTP (RFC 6238, SHA-1, 30 s, 6 digits) ------------------------------------------------------
def totp(secret_b32: str, at: float | None = None, step: int = 30, digits: int = 6) -> str:
    key = base64.b32decode(secret_b32.upper() + "=" * (-len(secret_b32) % 8))
    counter = int((time.time() if at is None else at) // step)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()  # noqa: S324 (RFC 6238)
    off = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % 10**digits
    return str(code).zfill(digits)


def verify_totp(secret_b32: str, code: str, at: float | None = None, window: int = 1) -> bool:
    now = time.time() if at is None else at
    return any(hmac.compare_digest(totp(secret_b32, now + d * 30).encode(), code.encode()) for d in range(-window, window + 1))


def matching_counter(secret_b32: str, code: str, last_used: int | None, at: float | None = None,
                     window: int = 1) -> int | None:
    """The time step this code belongs to, or None. A step at or before `last_used` is refused, so a code works once."""
    now = time.time() if at is None else at
    for d in range(-window, window + 1):
        t = now + d * 30
        step = int(t // 30)
        if (last_used is None or step > last_used) and hmac.compare_digest(totp(secret_b32, t).encode(), code.encode()):
            return step
    return None
