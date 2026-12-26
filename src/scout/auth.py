"""Authentication: one password, created at first launch, and sessions.

- Password: scrypt (OWASP parameters N=2^17, r=8, p=1), 12 to 128 characters.
- Until it exists, only the setup page works, with a one-time code written in the logs.
- Sessions: random token in an HttpOnly, Secure, SameSite=Strict cookie, stored hashed,
  7 days. Changing the password closes every other session.
- Brute force: 5 failures in a row lock login and setup for 60 s.
"""

import base64
import hashlib
import hmac
import secrets
import sqlite3
import time
from collections.abc import Callable

PASSWORD_MIN = 12
PASSWORD_MAX = 128
SESSION_DAYS = 7
MAX_FAILURES = 5
LOCK_S = 60
_N, _R, _P = 2**17, 8, 1


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=256 * 2**20)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(key)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, key = stored.split("$")
    except ValueError:
        return False
    if algo != "scrypt":
        return False
    got = hashlib.scrypt(
        password.encode(),
        salt=base64.b64decode(salt),
        n=int(n),
        r=int(r),
        p=int(p),
        maxmem=256 * 2**20,
    )
    return hmac.compare_digest(got, base64.b64decode(key))


def check_password_rules(password: str) -> None:
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise ValueError("password_length")


def _hash_session(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT password_hash FROM app").fetchone()
    return None if row is None else row[0]


def open_session(conn: sqlite3.Connection, now: float | None = None) -> str:
    now = now or time.time()
    token = secrets.token_urlsafe(32)
    conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    conn.execute(
        "INSERT INTO sessions (hash, created_at, expires_at) VALUES (?, ?, ?)",
        (_hash_session(token), now, now + SESSION_DAYS * 86400),
    )
    return token


def session_valid(conn: sqlite3.Connection, token: str, now: float | None = None) -> bool:
    if not token:
        return False
    row = conn.execute(
        "SELECT 1 FROM sessions WHERE hash = ? AND expires_at > ?",
        (_hash_session(token), now or time.time()),
    ).fetchone()
    return row is not None


def close_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE hash = ?", (_hash_session(token),))


def close_other_sessions(conn: sqlite3.Connection, keep: str) -> None:
    conn.execute("DELETE FROM sessions WHERE hash <> ?", (_hash_session(keep),))


class Throttle:
    """5 failures in a row lock for 60 s. One user: one counter for everyone."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.failures = 0
        self.locked_until = 0.0

    def locked(self) -> float:
        """Seconds left before a new try is allowed, 0 if allowed."""
        return max(0.0, self.locked_until - self.clock())

    def failed(self) -> None:
        self.failures += 1
        if self.failures >= MAX_FAILURES:
            self.failures = 0
            self.locked_until = self.clock() + LOCK_S

    def succeeded(self) -> None:
        self.failures = 0
