"""PostgreSQL Database Backend Implementation for multi-replica / HA KubeGuard deployments."""

from __future__ import annotations

import time
import logging
from typing import Any, Dict, List, Optional, Tuple
from contextlib import contextmanager

from storage.database import DatabaseBackend

logger = logging.getLogger("kubeguard-storage-postgres")


class PostgresBackend(DatabaseBackend):
    """PostgreSQL implementation of DatabaseBackend supporting connection pooling and distributed locks."""

    def __init__(
        self,
        host: str = "localhost",
        port: int = 5432,
        dbname: str = "kubeguard",
        user: str = "postgres",
        password: str = "",
        sslmode: str = "disable",
        pool_size: int = 5,
        max_overflow: int = 10,
    ) -> None:
        self.host = host
        self.port = port
        self.dbname = dbname
        self.user = user
        self.password = password
        self.sslmode = sslmode
        self.pool_size = pool_size
        self.max_overflow = max_overflow

        self._pool = None
        self._init_pool()

    @property
    def backend_type(self) -> str:
        return "postgresql"

    def _init_pool(self) -> None:
        try:
            import psycopg2.pool
            self._pool = psycopg2.pool.ThreadedConnectionPool(
                minconn=1,
                maxconn=self.pool_size + self.max_overflow,
                host=self.host,
                port=self.port,
                dbname=self.dbname,
                user=self.user,
                password=self.password,
                sslmode=self.sslmode,
            )
            logger.info(f"Initialized PostgreSQL connection pool to {self.host}:{self.port}/{self.dbname}")
        except Exception as e:
            logger.error(f"Failed to initialize PostgreSQL connection pool: {e}")
            self._pool = None

    @contextmanager
    def _connect(self):
        if not self._pool:
            self._init_pool()

        if not self._pool:
            raise RuntimeError("PostgreSQL connection pool unavailable")

        conn = self._pool.getconn()
        try:
            yield conn
        finally:
            self._pool.putconn(conn)

    def _convert_query(self, query: str) -> str:
        """Convert '?' parameter placeholders (SQLite-style) to '%s' (psycopg2-style)."""
        return query.replace("?", "%s")

    def is_healthy(self) -> bool:
        try:
            with self._connect() as conn:
                with conn.cursor() as cursor:
                    cursor.execute("SELECT 1")
                    return cursor.fetchone() is not None
        except Exception as e:
            logger.error(f"PostgreSQL health check failed: {e}")
            return False

    def execute(self, query: str, params: Tuple[Any, ...] = ()) -> int:
        q_converted = self._convert_query(query)
        with self._connect() as conn:
            with conn.cursor() as cursor:
                cursor.execute(q_converted, params)
                conn.commit()
                return cursor.rowcount

    def fetchall(self, query: str, params: Tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
        q_converted = self._convert_query(query)
        with self._connect() as conn:
            import psycopg2.extras
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cursor:
                cursor.execute(q_converted, params)
                rows = cursor.fetchall()
                return [dict(r) for r in rows]

    def fetchone(self, query: str, params: Tuple[Any, ...] = ()) -> Optional[Dict[str, Any]]:
        q_converted = self._convert_query(query)
        with self._connect() as conn:
            import psycopg2.extras
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cursor:
                cursor.execute(q_converted, params)
                row = cursor.fetchone()
                return dict(row) if row else None

    def acquire_lock(self, lock_key: str, owner_id: str, ttl_seconds: float = 60.0) -> bool:
        """Acquire lock in PostgreSQL via atomic INSERT ... ON CONFLICT DO UPDATE query."""
        now = time.time()
        expires = now + ttl_seconds
        create_sql = """
        CREATE TABLE IF NOT EXISTS healing_locks (
            lock_key VARCHAR(255) PRIMARY KEY,
            owner_id VARCHAR(255) NOT NULL,
            acquired_at DOUBLE PRECISION NOT NULL,
            expires_at DOUBLE PRECISION NOT NULL
        );
        """
        try:
            self.execute(create_sql)
            with self._connect() as conn:
                with conn.cursor() as cursor:
                    # Clean up expired lock if exists
                    cursor.execute("DELETE FROM healing_locks WHERE lock_key = %s AND expires_at < %s", (lock_key, now))
                    cursor.execute(
                        """
                        INSERT INTO healing_locks (lock_key, owner_id, acquired_at, expires_at)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (lock_key) DO UPDATE
                        SET owner_id = EXCLUDED.owner_id,
                            acquired_at = EXCLUDED.acquired_at,
                            expires_at = EXCLUDED.expires_at
                        WHERE healing_locks.expires_at < %s;
                        """,
                        (lock_key, owner_id, now, expires, now),
                    )
                    conn.commit()
                    return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"Error acquiring PostgreSQL lock '{lock_key}': {e}")
            return False

    def release_lock(self, lock_key: str, owner_id: str) -> bool:
        sql = "DELETE FROM healing_locks WHERE lock_key = %s AND owner_id = %s"
        try:
            with self._connect() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(sql, (lock_key, owner_id))
                    conn.commit()
                    return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"Error releasing PostgreSQL lock '{lock_key}': {e}")
            return False

    def reclaim_stale_locks(self, now: Optional[float] = None) -> int:
        ts = now if now is not None else time.time()
        sql = "DELETE FROM healing_locks WHERE expires_at < %s"
        try:
            with self._connect() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(sql, (ts,))
                    conn.commit()
                    count = cursor.rowcount
                    if count > 0:
                        logger.info(f"Reclaimed {count} expired distributed lock(s) from PostgreSQL database.")
                    return count
        except Exception as e:
            logger.error(f"Error reclaiming stale PostgreSQL locks: {e}")
            return 0

    def close(self) -> None:
        if self._pool:
            try:
                self._pool.closeall()
                logger.info("Closed PostgreSQL connection pool.")
            except Exception:
                pass
