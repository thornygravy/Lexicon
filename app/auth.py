"""Accounts, sign-in sessions, two-step codes and each person's Recently viewed list.

Nothing here knows about HTTP. app/accounts_api.py turns it into routes and a middleware.

What is stored, all in the same SQLite file as the index (in /config, never in the library):
  users           name, scrypt password hash, admin flag, two-step secret
  sessions        a hash of each signed-in browser's cookie value, so a copy of the database can't be used to sign in
  recovery_codes  one-use codes for when the authenticator app is lost (hashed too)
  viewed          the documents each person opened lately
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import math
import re
import secrets
import struct
import threading
import time
from dataclasses import dataclass, field

from .db import Database

log = logging.getLogger("lexicon.auth")

SESSION_SECONDS = 30 * 24 * 3600  # signed in for a month, counted from the last time the browser was used
SESSION_TOUCH = 3600  # push that month forward at most once an hour
CHALLENGE_SECONDS = 300  # time allowed between the password and the code
VIEWED_KEPT = 50
MIN_PASSWORD = 8
MAX_PASSWORD = 256
USERNAME = re.compile(r"^[\w.@+-]{1,64}$")
ISSUER = "Lexicon"

# OWASP's scrypt recommendation for memory 32 MiB: N=2^15, r=8, p=3. The numbers are stored with every
# hash, so they can be raised later without locking anyone out.
SCRYPT = (2**15, 8, 3)


def now() -> int:
    return int(time.time())


class AuthError(Exception):
    """Something the person can be told: a status code, a plain sentence, and how long to wait if it's a lockout."""

    def __init__(self, status: int, message: str, retry_after: int = 0):
        super().__init__(message)
        self.status = status
        self.message = message
        self.retry_after = retry_after


# ---------------------------------------------------------------------------------------------- passwords


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str, params: tuple[int, int, int] = SCRYPT) -> str:
    n, r, p = params
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=96 * 1024 * 1024, dklen=32)
    return f"scrypt${n}${r}${p}${_b64(salt)}${_b64(digest)}"


def check_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        want = base64.b64decode(digest)
        got = hashlib.scrypt(
            password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
            maxmem=96 * 1024 * 1024, dklen=len(want),
        )
        return hmac.compare_digest(got, want)
    except (ValueError, TypeError):
        return False


_dummy: str | None = None


def _dummy_hash() -> str:
    """Checked against when the name doesn't exist, so 'no such person' takes as long as 'wrong password'."""
    global _dummy
    if _dummy is None:
        _dummy = hash_password(secrets.token_urlsafe(12))
    return _dummy


def check_new_password(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise AuthError(400, f"Use at least {MIN_PASSWORD} characters.")
    if len(password) > MAX_PASSWORD:
        raise AuthError(400, f"Use at most {MAX_PASSWORD} characters.")


# ---------------------------------------------------------------------------------------- two-step codes
# RFC 6238 (the codes in Aegis, Google Authenticator, 1Password and the rest): HMAC-SHA1, 30 seconds, 6 digits.


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def totp_code(secret: str, step: int, digits: int = 6) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    number = (struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF) % (10**digits)
    return str(number).zfill(digits)


def verify_totp(secret: str, code: str, after_step: int = 0, at: float | None = None) -> int | None:
    """The 30-second step the code belongs to, or None. A step at or before after_step was already used.

    The step before and after the current one are accepted too, for a phone clock a few seconds off.
    """
    code = re.sub(r"\s", "", code or "")
    if not re.fullmatch(r"\d{6}", code):
        return None
    current = int((time.time() if at is None else at) // 30)
    for step in (current, current - 1, current + 1):
        if step > after_step and hmac.compare_digest(totp_code(secret, step), code):
            return step
    return None


def otpauth_uri(secret: str, username: str) -> str:
    from urllib.parse import quote

    return f"otpauth://totp/{quote(ISSUER)}:{quote(username)}?secret={secret}&issuer={quote(ISSUER)}&algorithm=SHA1&digits=6&period=30"


_CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i


def new_recovery_codes(count: int = 8) -> list[str]:
    def one() -> str:
        letters = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(10))
        return f"{letters[:5]}-{letters[5:]}"

    return [one() for _ in range(count)]


def _recovery_hash(code: str) -> str:
    return hashlib.sha256(re.sub(r"[^a-z0-9]", "", code.lower()).encode()).hexdigest()


# ------------------------------------------------------------------------------------------ lockouts


class Limiter:
    """Slows down guessing. Failures are counted per key (an address, a name); after a few in a row the key is
    locked for a minute, then two, four, and so on up to a quarter of an hour. A success clears the person's own
    count. Kept in memory: restarting the container is not something a stranger can do."""

    def __init__(self, free: int = 5, window: int = 900, base: int = 60, cap: int = 900):
        self.free, self.window, self.base, self.cap = free, window, base, cap
        self._seen: dict[str, list[float]] = {}  # key -> [failures, last failure, locked until]
        self._lock = threading.Lock()

    def blocked(self, *keys: str) -> int:
        """Seconds still to wait, 0 if the attempt may go ahead."""
        t = time.time()
        with self._lock:
            remaining = max((self._seen[k][2] - t for k in keys if k in self._seen), default=0.0)
        return math.ceil(remaining) if remaining > 0 else 0

    def fail(self, *keys: str) -> None:
        t = time.time()
        with self._lock:
            for key in keys:
                entry = self._seen.get(key)
                if entry is None or t - entry[1] > self.window:
                    entry = self._seen[key] = [0, t, 0.0]
                entry[0] += 1
                entry[1] = t
                free = self.free * 4 if key.startswith("ip:") else self.free  # an address is often a whole household, or a proxy
                if entry[0] >= free:
                    entry[2] = t + min(self.cap, self.base * 2 ** min(entry[0] - free, 10))
            if len(self._seen) > 5000:  # a flood of different addresses: drop the oldest quarter
                for key, _ in sorted(self._seen.items(), key=lambda kv: kv[1][1])[:1250]:
                    del self._seen[key]

    def clear(self, *keys: str) -> None:
        with self._lock:
            for key in keys:
                self._seen.pop(key, None)


def wait_text(seconds: int) -> str:
    if seconds < 90:
        return f"{max(seconds, 1)} seconds"
    return f"{round(seconds / 60)} minutes"


@dataclass
class _Challenge:
    user_id: int
    expires: float
    fails: int = 0


@dataclass
class Auth:
    db: Database
    limiter: Limiter = field(default_factory=Limiter)

    def __post_init__(self) -> None:
        self._challenges: dict[str, _Challenge] = {}
        self._lock = threading.Lock()
        self._enabled_until = 0.0
        self._enabled = False

    # ------------------------------------------------------------------------------------------ users

    def enabled(self) -> bool:
        """Whether anyone has to sign in. True as soon as there is one account. Checked a couple of times a
        second at most, since every request asks."""
        t = time.time()
        if t >= self._enabled_until:
            self._enabled = self.db.conn().execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None
            self._enabled_until = t + 2
        return self._enabled

    def forget_enabled(self) -> None:
        self._enabled_until = 0.0

    def user(self, user_id: int):
        return self.db.conn().execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()

    def user_by_name(self, name: str):
        return self.db.conn().execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()

    def users(self) -> list[dict]:
        rows = self.db.conn().execute(
            """SELECT u.*, (SELECT MAX(last_seen) FROM sessions s WHERE s.user_id = u.id) AS last_seen
               FROM users u ORDER BY u.username COLLATE NOCASE"""
        ).fetchall()
        return [{**public_user(r), "created_at": r["created_at"], "last_seen": r["last_seen"], "disabled": bool(r["disabled"])} for r in rows]

    def create_user(self, username: str, password: str, admin: bool = False, enforce_length: bool = True) -> int:
        username = (username or "").strip()
        if not USERNAME.match(username):
            raise AuthError(400, "A username can use letters, numbers and . _ @ + - (up to 64).")
        if enforce_length:
            check_new_password(password)
        if self.user_by_name(username):
            raise AuthError(409, "That username is taken.")
        conn = self.db.conn()
        cur = conn.execute(
            "INSERT INTO users (username, pw_hash, is_admin, created_at) VALUES (?, ?, ?, ?)",
            (username, hash_password(password), 1 if admin else 0, now()),
        )
        conn.commit()
        self.forget_enabled()
        return int(cur.lastrowid)

    def bootstrap(self, username: str | None, password: str | None) -> None:
        """LEXICON_USER and LEXICON_PASSWORD make the first account, an admin, if that name doesn't exist yet.
        They are not a way to change a password later, since the account lives in the database."""
        if not username or not password:
            return
        if self.user_by_name(username):
            return
        if len(password) < MIN_PASSWORD:
            log.warning("LEXICON_PASSWORD is shorter than %d characters. Change it from Settings once you're in.", MIN_PASSWORD)
        self.create_user(username, password, admin=True, enforce_length=False)
        log.info("Created the account %r from LEXICON_USER and LEXICON_PASSWORD.", username)

    def set_password(self, user_id: int, password: str, keep_session: str | None = None) -> None:
        check_new_password(password)
        conn = self.db.conn()
        conn.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_password(password), user_id))
        conn.commit()
        self.revoke_all(user_id, keep=keep_session)

    def _other_admins(self, user_id: int) -> int:
        return self.db.conn().execute(
            "SELECT COUNT(*) FROM users WHERE is_admin=1 AND disabled=0 AND id<>?", (user_id,)
        ).fetchone()[0]

    def update_user(self, user_id: int, *, admin: bool | None = None, disabled: bool | None = None) -> None:
        row = self.user(user_id)
        if not row:
            raise AuthError(404, "No such user.")
        losing_admin = row["is_admin"] and not row["disabled"] and (admin is False or disabled is True)
        if losing_admin and not self._other_admins(user_id):
            raise AuthError(400, "There has to be at least one admin who can sign in.")
        conn = self.db.conn()
        if admin is not None:
            conn.execute("UPDATE users SET is_admin=? WHERE id=?", (1 if admin else 0, user_id))
        if disabled is not None:
            conn.execute("UPDATE users SET disabled=? WHERE id=?", (1 if disabled else 0, user_id))
        conn.commit()
        if disabled:
            self.revoke_all(user_id)

    def delete_user(self, user_id: int, force: bool = False) -> None:
        row = self.user(user_id)
        if not row:
            raise AuthError(404, "No such user.")
        if not force and row["is_admin"] and not row["disabled"] and not self._other_admins(user_id):
            raise AuthError(400, "There has to be at least one admin who can sign in.")
        conn = self.db.conn()
        conn.execute("DELETE FROM users WHERE id=?", (user_id,))  # sessions, codes and history go with it
        conn.commit()
        self.forget_enabled()

    # -------------------------------------------------------------------------------------------- sign-in

    def start_login(self, username: str, password: str, ip: str):
        """Check a name and password. Returns (user, None) when that is enough, or (user, challenge) when the
        account has a second step: the challenge is handed back with the code."""
        name = (username or "").strip()[:64]
        keys = (f"ip:{ip}", f"user:{name.lower()}")
        wait = self.limiter.blocked(*keys)
        if wait:
            raise AuthError(429, f"Too many attempts. Try again in {wait_text(wait)}.", wait)
        row = self.user_by_name(name) if name else None
        ok = check_password((password or "")[:MAX_PASSWORD], row["pw_hash"] if row else _dummy_hash())  # always do the work
        if not row or not ok or row["disabled"]:
            self.limiter.fail(*keys)
            raise AuthError(401, "Wrong username or password.")
        self.limiter.clear(keys[1])
        if row["totp_on"]:
            return row, self._new_challenge(row["id"])
        return row, None

    def finish_login(self, challenge: str, code: str, ip: str):
        with self._lock:
            held = self._challenges.get(challenge or "")
            if held and held.expires < time.time():
                del self._challenges[challenge]
                held = None
        if not held:
            raise AuthError(401, "That sign-in timed out. Start again.")
        keys = (f"ip:{ip}", f"code:{held.user_id}")
        wait = self.limiter.blocked(*keys)
        if wait:
            raise AuthError(429, f"Too many attempts. Try again in {wait_text(wait)}.", wait)
        row = self.user(held.user_id)
        if not row or row["disabled"] or not self._accept_code(row, code):
            self.limiter.fail(*keys)
            with self._lock:
                held.fails += 1
                if held.fails >= 5:
                    self._challenges.pop(challenge, None)
            raise AuthError(401, "That code didn't work.")
        self.limiter.clear(keys[1])
        with self._lock:
            self._challenges.pop(challenge, None)
        return row

    def _new_challenge(self, user_id: int) -> str:
        token = secrets.token_urlsafe(24)
        with self._lock:
            t = time.time()
            for k in [k for k, c in self._challenges.items() if c.expires < t]:
                del self._challenges[k]
            self._challenges[token] = _Challenge(user_id, t + CHALLENGE_SECONDS)
        return token

    def _accept_code(self, row, code: str) -> bool:
        """An authenticator code (each works once) or one of the recovery codes (each works once)."""
        code = (code or "").strip()
        if re.fullmatch(r"\d{3}\s?\d{3}", code):
            return self._use_totp(row, code)
        return self._use_recovery_code(row["id"], code)

    def _use_totp(self, row, code: str) -> bool:
        if not row["totp_secret"]:
            return False
        step = verify_totp(row["totp_secret"], code, row["totp_step"])
        if step is None:
            return False
        conn = self.db.conn()
        cur = conn.execute("UPDATE users SET totp_step=? WHERE id=? AND totp_step<?", (step, row["id"], step))
        conn.commit()
        return cur.rowcount == 1  # False if the same code was spent a moment ago

    def _use_recovery_code(self, user_id: int, code: str) -> bool:
        if len(re.sub(r"[^a-z0-9]", "", code.lower())) != 10:
            return False
        conn = self.db.conn()
        cur = conn.execute(
            "UPDATE recovery_codes SET used_at=? WHERE user_id=? AND code_hash=? AND used_at IS NULL",
            (now(), user_id, _recovery_hash(code)),
        )
        conn.commit()
        return cur.rowcount == 1

    def check_secret(self, row, password: str) -> None:
        """Re-ask for the password before something that matters (changing it, the second step)."""
        keys = (f"pw:{row['id']}",)
        wait = self.limiter.blocked(*keys)
        if wait:
            raise AuthError(429, f"Too many attempts. Try again in {wait_text(wait)}.", wait)
        if not check_password((password or "")[:MAX_PASSWORD], row["pw_hash"]):
            self.limiter.fail(*keys)
            raise AuthError(403, "That password isn't right.")
        self.limiter.clear(*keys)

    # ------------------------------------------------------------------------------------------ sessions

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def new_session(self, user_id: int, ip: str, agent: str) -> str:
        token = secrets.token_urlsafe(32)
        t = now()
        conn = self.db.conn()
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (t,))
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, last_seen, expires_at, ip, agent) VALUES (?,?,?,?,?,?,?)",
            (self._token_hash(token), user_id, t, t, t + SESSION_SECONDS, ip[:64], (agent or "")[:200]),
        )
        conn.commit()
        return token

    def session_user(self, token: str):
        """The account a session cookie belongs to, or None. Returns the row with the session's hash added."""
        if not token or len(token) > 100:
            return None
        h = self._token_hash(token)
        conn = self.db.conn()
        row = conn.execute(
            "SELECT u.*, s.last_seen AS s_seen, s.expires_at AS s_expires FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash=?",
            (h,),
        ).fetchone()
        t = now()
        if not row or row["s_expires"] < t or row["disabled"]:
            return None
        if t - row["s_seen"] > SESSION_TOUCH:
            conn.execute("UPDATE sessions SET last_seen=?, expires_at=? WHERE token_hash=?", (t, t + SESSION_SECONDS, h))
            conn.commit()
        return {**{k: row[k] for k in row.keys()}, "session": h}

    def revoke(self, token: str) -> None:
        conn = self.db.conn()
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (self._token_hash(token),))
        conn.commit()

    def revoke_all(self, user_id: int, keep: str | None = None) -> int:
        conn = self.db.conn()
        cur = conn.execute("DELETE FROM sessions WHERE user_id=? AND token_hash IS NOT ?", (user_id, keep))
        conn.commit()
        return cur.rowcount

    def session_count(self, user_id: int) -> int:
        return self.db.conn().execute(
            "SELECT COUNT(*) FROM sessions WHERE user_id=? AND expires_at>=?", (user_id, now())
        ).fetchone()[0]

    # ------------------------------------------------------------------------------------- two-step setup

    def begin_totp(self, row, password: str) -> tuple[str, str]:
        """Make a secret for the person to add to their authenticator app. It isn't active until a code from
        the app has been entered (enable_totp)."""
        self.check_secret(row, password)
        if row["totp_on"]:
            raise AuthError(400, "Two-step sign-in is already on.")
        secret = new_totp_secret()
        conn = self.db.conn()
        conn.execute("UPDATE users SET totp_secret=?, totp_step=0 WHERE id=?", (secret, row["id"]))
        conn.commit()
        return secret, otpauth_uri(secret, row["username"])

    def enable_totp(self, row, code: str) -> list[str]:
        fresh = self.user(row["id"])
        if fresh["totp_on"] or not fresh["totp_secret"]:
            raise AuthError(400, "Start setting up two-step sign-in first.")
        keys = (f"code:{row['id']}",)
        wait = self.limiter.blocked(*keys)
        if wait:
            raise AuthError(429, f"Too many attempts. Try again in {wait_text(wait)}.", wait)
        step = verify_totp(fresh["totp_secret"], code, 0)
        if step is None:
            self.limiter.fail(*keys)
            raise AuthError(400, "That code didn't match. Check the code in your app and try again.")
        self.limiter.clear(*keys)
        conn = self.db.conn()
        conn.execute("UPDATE users SET totp_on=1, totp_step=? WHERE id=?", (step, row["id"]))
        conn.commit()
        return self._store_recovery_codes(row["id"])

    def _store_recovery_codes(self, user_id: int) -> list[str]:
        codes = new_recovery_codes()
        conn = self.db.conn()
        conn.execute("DELETE FROM recovery_codes WHERE user_id=?", (user_id,))
        conn.executemany(
            "INSERT INTO recovery_codes (user_id, code_hash) VALUES (?, ?)", [(user_id, _recovery_hash(c)) for c in codes]
        )
        conn.commit()
        return codes

    def _require_second_step(self, row, password: str, code: str) -> None:
        self.check_secret(row, password)
        fresh = self.user(row["id"])
        if not fresh["totp_on"]:
            raise AuthError(400, "Two-step sign-in isn't on.")
        keys = (f"code:{row['id']}",)
        wait = self.limiter.blocked(*keys)
        if wait:
            raise AuthError(429, f"Too many attempts. Try again in {wait_text(wait)}.", wait)
        if not self._accept_code(fresh, code):
            self.limiter.fail(*keys)
            raise AuthError(403, "That code didn't work.")
        self.limiter.clear(*keys)

    def disable_totp(self, row, password: str, code: str) -> None:
        self._require_second_step(row, password, code)
        self.reset_totp(row["id"])

    def reset_totp(self, user_id: int) -> None:
        """Turn two-step sign-in off for someone (their own choice, or an admin helping after a lost phone)."""
        conn = self.db.conn()
        conn.execute("UPDATE users SET totp_on=0, totp_secret=NULL, totp_step=0 WHERE id=?", (user_id,))
        conn.execute("DELETE FROM recovery_codes WHERE user_id=?", (user_id,))
        conn.commit()

    def new_codes(self, row, password: str, code: str) -> list[str]:
        self._require_second_step(row, password, code)
        return self._store_recovery_codes(row["id"])

    def recovery_codes_left(self, user_id: int) -> int:
        return self.db.conn().execute(
            "SELECT COUNT(*) FROM recovery_codes WHERE user_id=? AND used_at IS NULL", (user_id,)
        ).fetchone()[0]

    # ---------------------------------------------------------------------------------- Recently viewed

    def viewed_ids(self, user_id: int, limit: int = 24) -> list[int]:
        rows = self.db.conn().execute(
            "SELECT doc_id FROM viewed WHERE user_id=? ORDER BY viewed_at DESC LIMIT ?", (user_id, limit)
        )
        return [r["doc_id"] for r in rows]

    def add_viewed(self, user_id: int, doc_id: int) -> None:
        conn = self.db.conn()
        if not conn.execute("SELECT 1 FROM documents WHERE id=?", (doc_id,)).fetchone():
            raise AuthError(404, "No such document.")
        conn.execute(
            """INSERT INTO viewed (user_id, doc_id, viewed_at) VALUES (?, ?, ?)
               ON CONFLICT(user_id, doc_id) DO UPDATE SET viewed_at = excluded.viewed_at""",
            (user_id, doc_id, time.time_ns() // 1000),
        )
        conn.execute(
            """DELETE FROM viewed WHERE user_id=? AND doc_id NOT IN
               (SELECT doc_id FROM viewed WHERE user_id=? ORDER BY viewed_at DESC LIMIT ?)""",
            (user_id, user_id, VIEWED_KEPT),
        )
        conn.commit()

    def clear_viewed(self, user_id: int) -> None:
        conn = self.db.conn()
        conn.execute("DELETE FROM viewed WHERE user_id=?", (user_id,))
        conn.commit()

    def import_viewed(self, user_id: int, ids: list[int]) -> int:
        """A device's own history (newest first), taken in once, only into an empty list."""
        conn = self.db.conn()
        if conn.execute("SELECT 1 FROM viewed WHERE user_id=? LIMIT 1", (user_id,)).fetchone():
            return 0
        ids = [i for i in dict.fromkeys(ids) if isinstance(i, int)][:VIEWED_KEPT]
        t = time.time_ns() // 1000
        added = 0
        for position, doc_id in enumerate(ids):
            if conn.execute("SELECT 1 FROM documents WHERE id=?", (doc_id,)).fetchone():
                conn.execute("INSERT OR IGNORE INTO viewed (user_id, doc_id, viewed_at) VALUES (?,?,?)", (user_id, doc_id, t - position * 1000))
                added += 1
        conn.commit()
        return added


def public_user(row) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "admin": bool(row["is_admin"]),
        "two_step": bool(row["totp_on"]),
    }
