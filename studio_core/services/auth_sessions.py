"""Opaque, expiring sessions and persistent local login-throttle ledger.

Only token hashes and hashed account identifiers are persisted. All mutations use
SQLite transactions so independent local processes share the same lockout state.
"""
from __future__ import annotations

import hashlib
import math
import os
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from studio_core.services.windows_acl import apply_windows_acl

_WINDOWS_ACL_LOCK = threading.Lock()
_WINDOWS_ACL_HARDENED: set[str] = set()


class SessionStoreError(RuntimeError):
    """Raised when the session store cannot safely be accessed."""


class SessionManager:
    LOGIN_THRESHOLD = 5
    LOGIN_WINDOW_SECONDS = 15 * 60
    LOGIN_LOCK_SECONDS = (30, 120, 300, 900)
    LOGIN_PROGRESS_RESET_SECONDS = 24 * 60 * 60

    def __init__(self, store_path: str | Path, *, ttl_seconds: int = 8 * 60 * 60, clock=None):
        if ttl_seconds < 60:
            raise ValueError("ttl_seconds must be at least 60")
        self.store_path = Path(store_path)
        self.ttl_seconds = ttl_seconds
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()

    @staticmethod
    def _hash_token(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _account_key(account_name: str) -> str:
        normalized = str(account_name or "").strip().casefold()
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None:
            raise ValueError("clock must return timezone-aware datetime")
        return value.astimezone(timezone.utc)

    @staticmethod
    def _iso(value: datetime) -> str:
        return value.astimezone(timezone.utc).isoformat()

    def _secure_file_permissions(self) -> None:
        for candidate in (self.store_path, Path(f"{self.store_path}-wal"), Path(f"{self.store_path}-shm")):
            try:
                if candidate.exists():
                    os.chmod(candidate, 0o600)
            except FileNotFoundError:
                if candidate == self.store_path:
                    raise SessionStoreError("session database disappeared during permission hardening")
            except OSError as exc:
                raise SessionStoreError("session store permissions could not be secured") from exc

    @staticmethod
    def _enable_wal_with_retry(connection: sqlite3.Connection) -> None:
        deadline = time.monotonic() + 8.0
        delay = 0.01
        while True:
            try:
                connection.execute("PRAGMA journal_mode=WAL")
                return
            except sqlite3.OperationalError as exc:
                if not any(marker in str(exc).lower() for marker in ("locked", "busy")):
                    raise
                if time.monotonic() >= deadline:
                    raise
                time.sleep(delay)
                delay = min(delay * 2, 0.25)

    def _connect(self) -> sqlite3.Connection:
        connection = None
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                private_directory = str(self.store_path.parent.resolve())
                with _WINDOWS_ACL_LOCK:
                    if private_directory not in _WINDOWS_ACL_HARDENED:
                        apply_windows_acl(self.store_path.parent, recursive=True, directory=True)
                        _WINDOWS_ACL_HARDENED.add(private_directory)
            connection = sqlite3.connect(self.store_path, timeout=10, isolation_level=None)
            connection.row_factory = sqlite3.Row
            self._enable_wal_with_retry(connection)
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute(
                """CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    credential_version INTEGER NOT NULL DEFAULT 0
                )"""
            )
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(sessions)")}
            if "credential_version" not in columns:
                connection.execute(
                    "ALTER TABLE sessions ADD COLUMN credential_version INTEGER NOT NULL DEFAULT 0"
                )
            connection.execute("CREATE INDEX IF NOT EXISTS sessions_user_id_idx ON sessions(user_id)")
            connection.execute(
                """CREATE TABLE IF NOT EXISTS login_attempts (
                    account_key TEXT PRIMARY KEY,
                    failures INTEGER NOT NULL DEFAULT 0,
                    lock_level INTEGER NOT NULL DEFAULT 0,
                    locked_until TEXT NOT NULL DEFAULT '',
                    last_failure_at TEXT NOT NULL DEFAULT ''
                )"""
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS login_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_key TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    lock_seconds INTEGER NOT NULL DEFAULT 0
                )"""
            )
            connection.execute("CREATE INDEX IF NOT EXISTS login_audit_time_idx ON login_audit(occurred_at)")
            self._secure_file_permissions()
            return connection
        except (OSError, sqlite3.Error, SessionStoreError) as exc:
            if connection is not None:
                connection.close()
            raise SessionStoreError("session store unavailable; refusing authentication") from exc

    def create(self, user_id: str, credential_version: int = 0) -> dict[str, str]:
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError("user_id must be a non-empty string")
        if not isinstance(credential_version, int) or credential_version < 0:
            raise ValueError("credential_version must be a non-negative integer")
        token = secrets.token_urlsafe(32)
        now = self._now()
        expires = now + timedelta(seconds=self.ttl_seconds)
        with self._lock:
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (self._iso(now),))
                connection.execute(
                    """INSERT INTO sessions(token_hash,user_id,created_at,expires_at,credential_version)
                       VALUES(?,?,?,?,?)""",
                    (self._hash_token(token), user_id, self._iso(now), self._iso(expires), credential_version),
                )
                connection.commit()
                self._secure_file_permissions()
            except (sqlite3.Error, SessionStoreError) as exc:
                connection.rollback()
                raise SessionStoreError("session creation failed") from exc
            finally:
                connection.close()
        return {"token": token, "expires_at": self._iso(expires)}

    def resolve(self, token: str) -> dict[str, str | int] | None:
        if not isinstance(token, str) or not token:
            return None
        now = self._now()
        with self._lock:
            connection = self._connect()
            try:
                row = connection.execute(
                    """SELECT user_id,created_at,expires_at,credential_version
                       FROM sessions WHERE token_hash=?""",
                    (self._hash_token(token),),
                ).fetchone()
                if row is None:
                    return None
                try:
                    expiry = datetime.fromisoformat(row["expires_at"])
                except (TypeError, ValueError) as exc:
                    raise SessionStoreError("session record malformed") from exc
                if expiry.tzinfo is None or expiry <= now:
                    connection.execute("DELETE FROM sessions WHERE token_hash=?", (self._hash_token(token),))
                    self._secure_file_permissions()
                    return None
                user_id = row["user_id"]
                if not isinstance(user_id, str) or not user_id.strip():
                    return None
                return {
                    "user_id": user_id,
                    "created_at": row["created_at"],
                    "expires_at": row["expires_at"],
                    "credential_version": int(row["credential_version"] or 0),
                }
            except sqlite3.Error as exc:
                raise SessionStoreError("session lookup failed") from exc
            finally:
                connection.close()

    def revoke(self, token: str) -> bool:
        if not isinstance(token, str) or not token:
            return False
        with self._lock:
            connection = self._connect()
            try:
                cursor = connection.execute("DELETE FROM sessions WHERE token_hash=?", (self._hash_token(token),))
                self._secure_file_permissions()
                return cursor.rowcount > 0
            except sqlite3.Error as exc:
                raise SessionStoreError("session revocation failed") from exc
            finally:
                connection.close()

    def revoke_user(self, user_id: str) -> int:
        if not isinstance(user_id, str) or not user_id:
            return 0
        with self._lock:
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                cursor = connection.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
                connection.commit()
                self._secure_file_permissions()
                return cursor.rowcount
            except (sqlite3.Error, SessionStoreError) as exc:
                connection.rollback()
                raise SessionStoreError("user session revocation failed") from exc
            finally:
                connection.close()

    def purge_expired(self) -> int:
        with self._lock:
            connection = self._connect()
            try:
                cursor = connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (self._iso(self._now()),))
                self._secure_file_permissions()
                return cursor.rowcount
            except sqlite3.Error as exc:
                raise SessionStoreError("expired-session cleanup failed") from exc
            finally:
                connection.close()

    def check_login_lockout(self, account_name: str) -> int:
        """Return remaining lock seconds; zero means another login attempt may run."""
        key = self._account_key(account_name)
        now = self._now()
        with self._lock:
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT failures,lock_level,locked_until,last_failure_at FROM login_attempts WHERE account_key=?",
                    (key,),
                ).fetchone()
                if row is None:
                    connection.commit()
                    return 0
                last = datetime.fromisoformat(row["last_failure_at"]) if row["last_failure_at"] else now
                if (now - last).total_seconds() >= self.LOGIN_PROGRESS_RESET_SECONDS:
                    connection.execute("DELETE FROM login_attempts WHERE account_key=?", (key,))
                    connection.commit()
                    return 0
                locked_until = datetime.fromisoformat(row["locked_until"]) if row["locked_until"] else None
                remaining = max(0, math.ceil((locked_until - now).total_seconds())) if locked_until else 0
                if remaining == 0 and locked_until:
                    connection.execute(
                        "UPDATE login_attempts SET locked_until='' WHERE account_key=?", (key,)
                    )
                connection.commit()
                return remaining
            except (sqlite3.Error, ValueError) as exc:
                connection.rollback()
                raise SessionStoreError("login throttle lookup failed") from exc
            finally:
                connection.close()

    def _audit_login(self, connection: sqlite3.Connection, key: str, outcome: str,
                     failures: int, lock_seconds: int, now: datetime) -> None:
        connection.execute(
            "INSERT INTO login_audit(account_key,outcome,occurred_at,failure_count,lock_seconds) VALUES(?,?,?,?,?)",
            (key, outcome, self._iso(now), failures, lock_seconds),
        )
        cutoff = self._iso(now - timedelta(days=90))
        connection.execute("DELETE FROM login_audit WHERE occurred_at < ?", (cutoff,))

    def record_login_failure(self, account_name: str) -> int:
        """Record a failed attempt and return any newly applied lockout duration."""
        key = self._account_key(account_name)
        now = self._now()
        with self._lock:
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT failures,lock_level,locked_until,last_failure_at FROM login_attempts WHERE account_key=?",
                    (key,),
                ).fetchone()
                failures = int(row["failures"]) if row else 0
                level = int(row["lock_level"]) if row else 0
                last = datetime.fromisoformat(row["last_failure_at"]) if row and row["last_failure_at"] else None
                locked_until = datetime.fromisoformat(row["locked_until"]) if row and row["locked_until"] else None
                if last and (now - last).total_seconds() >= self.LOGIN_PROGRESS_RESET_SECONDS:
                    failures, level, locked_until = 0, 0, None
                elif last and (now - last).total_seconds() >= self.LOGIN_WINDOW_SECONDS and (not locked_until or locked_until <= now):
                    failures = 0
                if locked_until and locked_until > now:
                    remaining = math.ceil((locked_until - now).total_seconds())
                    self._audit_login(connection, key, "blocked", failures, remaining, now)
                    connection.commit()
                    return remaining
                failures += 1
                lock_seconds = 0
                if failures >= self.LOGIN_THRESHOLD:
                    level = min(level + 1, len(self.LOGIN_LOCK_SECONDS))
                    lock_seconds = self.LOGIN_LOCK_SECONDS[level - 1]
                    locked_until = now + timedelta(seconds=lock_seconds)
                    failures = 0
                connection.execute(
                    """INSERT INTO login_attempts(account_key,failures,lock_level,locked_until,last_failure_at)
                       VALUES(?,?,?,?,?)
                       ON CONFLICT(account_key) DO UPDATE SET
                         failures=excluded.failures,lock_level=excluded.lock_level,
                         locked_until=excluded.locked_until,last_failure_at=excluded.last_failure_at""",
                    (key, failures, level, self._iso(locked_until) if locked_until else "", self._iso(now)),
                )
                self._audit_login(connection, key, "invalid", failures, lock_seconds, now)
                connection.commit()
                self._secure_file_permissions()
                return lock_seconds
            except (sqlite3.Error, ValueError, SessionStoreError) as exc:
                connection.rollback()
                raise SessionStoreError("login failure could not be recorded") from exc
            finally:
                connection.close()

    def record_login_success(self, account_name: str) -> None:
        key = self._account_key(account_name)
        now = self._now()
        with self._lock:
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("DELETE FROM login_attempts WHERE account_key=?", (key,))
                self._audit_login(connection, key, "success", 0, 0, now)
                connection.commit()
                self._secure_file_permissions()
            except (sqlite3.Error, SessionStoreError) as exc:
                connection.rollback()
                raise SessionStoreError("login success could not be recorded") from exc
            finally:
                connection.close()

    def clear_login_lockout(self, account_name: str) -> bool:
        """Local recovery operation: clear throttle state without touching sessions."""
        key = self._account_key(account_name)
        with self._lock:
            connection = self._connect()
            try:
                cursor = connection.execute("DELETE FROM login_attempts WHERE account_key=?", (key,))
                self._secure_file_permissions()
                return cursor.rowcount > 0
            except sqlite3.Error as exc:
                raise SessionStoreError("login lockout recovery failed") from exc
            finally:
                connection.close()
