"""SQLite Database Backend Implementation for single-replica/local KubeGuard deployments."""

from __future__ import annotations

import os
import time
import sqlite3
import logging
import threading
from typing import Any, Dict, List, Optional, Tuple
from contextlib import contextmanager

try:
    from kubeguard_cli.storage.database import DatabaseBackend
except ImportError:
    from storage.database import DatabaseBackend

logger = logging.getLogger("kubeguard-storage-sqlite")


class SQLiteBackend(DatabaseBackend):
    """SQLite implementation of DatabaseBackend for local development and single-replica setups."""

    def __init__(self, db_path: str = "/data/kubeguard.db") -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._ensure_parent_directory()
        self._verify_write_access()

    def _verify_write_access(self) -> None:
        """Verify that SQLite database path and directory are actually writable by creating and removing a test file."""
        if self.db_path == ":memory:" or self.db_path.startswith("file::memory:"):
            return
        test_path = self.db_path + ".tmp_write_test"
        try:
            with open(test_path, "a") as f:
                f.write("")
            if os.path.exists(test_path):
                os.remove(test_path)
        except Exception as e:
            uid = os.getuid() if hasattr(os, "getuid") else "unknown"
            raise PermissionError(
                f"SQLite backend write verification failed for '{self.db_path}' (UID {uid}): {e}"
            ) from e

    def _ensure_parent_directory(self) -> None:
        db_dir = os.path.dirname(os.path.abspath(self.db_path))
        if db_dir and not os.path.exists(db_dir):
            os.makedirs(db_dir, exist_ok=True)

        # Validate write access on parent directory
        if db_dir and os.path.exists(db_dir) and not os.access(db_dir, os.W_OK):
            uid = os.getuid() if hasattr(os, "getuid") else "unknown"
            raise PermissionError(
                f"SQLite parent directory '{db_dir}' is not writable by current process UID {uid}."
            )

        # Validate write access on existing SQLite database file
        if os.path.exists(self.db_path):
            if not os.access(self.db_path, os.W_OK):
                try:
                    os.chmod(self.db_path, 0o664)
                except Exception as e:
                    logger.warning(
                        f"Could not update permissions on '{self.db_path}': {e}"
                    )
                if not os.access(self.db_path, os.W_OK):
                    uid = os.getuid() if hasattr(os, "getuid") else "unknown"
                    raise PermissionError(
                        f"SQLite database file '{self.db_path}' is not writable by current process UID {uid}."
                    )

    @property
    def backend_type(self) -> str:
        return "sqlite"

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA foreign_keys=ON;")
        except sqlite3.OperationalError as e:
            logger.warning(f"Could not set SQLite PRAGMAs: {e}")
        return conn

    @contextmanager
    def _connect(self):
        conn = self._get_connection()
        try:
            yield conn
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def is_healthy(self) -> bool:
        try:
            with self._lock:
                with self._connect() as conn:
                    cursor = conn.cursor()
                    cursor.execute("SELECT 1")
                    return cursor.fetchone() is not None
        except Exception as e:
            logger.error(f"SQLite health check failed: {e}")
            return False

    def execute(self, query: str, params: Tuple[Any, ...] = ()) -> int:
        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(query, params)
                conn.commit()
                return cursor.rowcount

    def fetchall(self, query: str, params: Tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(query, params)
                rows = cursor.fetchall()
                return [dict(r) for r in rows]

    def fetchone(self, query: str, params: Tuple[Any, ...] = ()) -> Optional[Dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(query, params)
                row = cursor.fetchone()
                return dict(row) if row else None

    def acquire_lock(self, lock_key: str, owner_id: str, ttl_seconds: float = 60.0) -> bool:
        """Acquire lock in SQLite via atomic query on healing_locks table."""
        start_t = time.time()
        now = start_t
        expires = now + ttl_seconds
        try:
            from metrics import kubeguard_db_lock_acquisition_duration_seconds, kubeguard_db_lock_conflicts_total
        except Exception:
            kubeguard_db_lock_acquisition_duration_seconds = None
            kubeguard_db_lock_conflicts_total = None

        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                # Create table if needed
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS healing_locks (
                        lock_key TEXT PRIMARY KEY,
                        owner_id TEXT NOT NULL,
                        acquired_at REAL NOT NULL,
                        expires_at REAL NOT NULL
                    )
                    """
                )
                # Cleanup expired lock
                cursor.execute("DELETE FROM healing_locks WHERE lock_key = ? AND expires_at < ?", (lock_key, now))
                try:
                    cursor.execute(
                        """
                        INSERT INTO healing_locks (lock_key, owner_id, acquired_at, expires_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (lock_key, owner_id, now, expires),
                    )
                    conn.commit()
                    if kubeguard_db_lock_acquisition_duration_seconds:
                        kubeguard_db_lock_acquisition_duration_seconds.observe(time.time() - start_t)
                    return True
                except sqlite3.IntegrityError:
                    conn.commit()
                    if kubeguard_db_lock_acquisition_duration_seconds:
                        kubeguard_db_lock_acquisition_duration_seconds.observe(time.time() - start_t)
                    if kubeguard_db_lock_conflicts_total:
                        kubeguard_db_lock_conflicts_total.inc()
                    return False

    def release_lock(self, lock_key: str, owner_id: str) -> bool:
        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM healing_locks WHERE lock_key = ? AND owner_id = ?", (lock_key, owner_id))
                conn.commit()
                return cursor.rowcount > 0

    def reclaim_stale_locks(self, now: Optional[float] = None) -> int:
        ts = now if now is not None else time.time()
        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                try:
                    cursor.execute("DELETE FROM healing_locks WHERE expires_at < ?", (ts,))
                    conn.commit()
                    count = cursor.rowcount
                    if count > 0:
                        logger.info(f"Reclaimed {count} expired distributed lock(s) from SQLite database.")
                    return count
                except Exception as e:
                    logger.error(f"Error reclaiming stale SQLite locks: {e}")
                    return 0

    def close(self) -> None:
        pass
