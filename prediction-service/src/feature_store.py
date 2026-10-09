"""SQLite-backed historical feature store for KubeGuard pod telemetry observations."""

from __future__ import annotations

import os
import sys
import time
import sqlite3
import logging
import threading
from typing import List, Optional, Tuple

logger = logging.getLogger("kubeguard-feature-store")

# Resolve path to import PodFeatures
current_dir = os.path.dirname(os.path.abspath(__file__))
feature_src = os.path.abspath(os.path.join(current_dir, "../../feature-service/src"))
if feature_src not in sys.path:
    sys.path.append(feature_src)

from feature_service import PodFeatures
from contextlib import contextmanager

from storage.database import DatabaseBackend
from storage.sqlite_backend import SQLiteBackend
from storage.migrations import MigrationManager

from metrics import (
    kubeguard_feature_store_observations_total,
    kubeguard_feature_store_errors_total,
    kubeguard_feature_store_records,
)


class FeatureStore:
    """Repository for persistent storage of pod feature observations using DatabaseBackend (SQLite or PostgreSQL)."""

    def __init__(self, db_path: Optional[str] = None, backend: Optional[DatabaseBackend] = None) -> None:
        """Initialize FeatureStore with DB path or DatabaseBackend instance."""
        if backend:
            self.backend = backend
        elif db_path:
            self.backend = SQLiteBackend(db_path=db_path)
        else:
            path = os.environ.get("FEATURE_STORE_PATH", "/data/kubeguard.db")
            self.backend = SQLiteBackend(db_path=path)

        # Run schema migrations
        MigrationManager(self.backend).initialize_schema()
        try:
            kubeguard_feature_store_records.set(self.count_features())
        except Exception:
            pass

    @property
    def db_path(self) -> str:
        if hasattr(self.backend, "db_path"):
            return getattr(self.backend, "db_path")
        return ""

    @contextmanager
    def _connect(self):
        if hasattr(self.backend, "_connect"):
            with self.backend._connect() as conn:
                yield conn
        else:
            yield None


    def save_feature(self, f: PodFeatures, timestamp: Optional[float] = None) -> bool:
        """Save a single PodFeatures observation to the configured DatabaseBackend."""
        if f.cpu_current is None or f.memory_current is None:
            logger.debug(f"Skipping storage for incomplete observation: {f.pod} in {f.namespace}")
            return False

        ts = timestamp if timestamp is not None else time.time()

        try:
            # Deduplication check
            check_sql = """
                SELECT id FROM feature_observations
                WHERE namespace = ? AND pod = ? AND ABS(timestamp - ?) < 5.0
                LIMIT 1
            """
            dup = self.backend.fetchone(check_sql, (f.namespace, f.pod, ts))
            if dup is not None:
                logger.debug(f"Skipping duplicate observation for pod '{f.pod}' in window.")
                return False

            insert_sql = """
                INSERT INTO feature_observations (
                    timestamp, namespace, pod,
                    cpu_current, cpu_average, cpu_max, cpu_min, cpu_trend,
                    memory_current, memory_average, memory_max, memory_min, memory_trend,
                    restart_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """
            self.backend.execute(
                insert_sql,
                (
                    ts,
                    f.namespace,
                    f.pod,
                    f.cpu_current,
                    f.cpu_average,
                    f.cpu_max,
                    f.cpu_min,
                    f.cpu_trend,
                    f.memory_current,
                    f.memory_average,
                    f.memory_max,
                    f.memory_min,
                    f.memory_trend,
                    f.restart_count,
                ),
            )

            kubeguard_feature_store_observations_total.inc()
            kubeguard_feature_store_records.set(self.count_features())
            return True
        except Exception as e:
            kubeguard_feature_store_errors_total.inc()
            logger.error(f"Error persisting feature observation: {e}")
            return False

    def count_features(self) -> int:
        """Return total count of feature observations in the database."""
        row = self.backend.fetchone("SELECT COUNT(*) as count FROM feature_observations")
        if row:
            return list(row.values())[0]
        return 0

    def get_features(self, limit: Optional[int] = None) -> List[PodFeatures]:
        """Retrieve all stored feature observations as a list of PodFeatures objects."""
        query = "SELECT * FROM feature_observations ORDER BY timestamp ASC"
        params = ()
        if limit:
            query += " LIMIT ?"
            params = (limit,)

        rows = self.backend.fetchall(query, params)
        results = []
        for row in rows:
            results.append(
                PodFeatures(
                    pod=row["pod"],
                    namespace=row["namespace"],
                    cpu_current=row["cpu_current"],
                    cpu_average=row["cpu_average"],
                    cpu_max=row["cpu_max"],
                    cpu_min=row["cpu_min"],
                    cpu_trend=row["cpu_trend"],
                    memory_current=row["memory_current"],
                    memory_average=row["memory_average"],
                    memory_max=row["memory_max"],
                    memory_min=row["memory_min"],
                    memory_trend=row["memory_trend"],
                    restart_count=row["restart_count"] or 0,
                )
            )
        return results

    def get_recent_features(self, seconds: float = 3600.0) -> List[PodFeatures]:
        """Retrieve feature observations recorded within the last N seconds."""
        cutoff = time.time() - seconds
        rows = self.backend.fetchall(
            "SELECT * FROM feature_observations WHERE timestamp >= ? ORDER BY timestamp ASC",
            (cutoff,),
        )
        results = []
        for row in rows:
            results.append(
                PodFeatures(
                    pod=row["pod"],
                    namespace=row["namespace"],
                    cpu_current=row["cpu_current"],
                    cpu_average=row["cpu_average"],
                    cpu_max=row["cpu_max"],
                    cpu_min=row["cpu_min"],
                    cpu_trend=row["cpu_trend"],
                    memory_current=row["memory_current"],
                    memory_average=row["memory_average"],
                    memory_max=row["memory_max"],
                    memory_min=row["memory_min"],
                    memory_trend=row["memory_trend"],
                    restart_count=row["restart_count"] or 0,
                )
            )
        return results

    def get_pod_feature_history(
        self, namespace: str, pod: str, seconds: float = 3600.0
    ) -> List[PodFeatures]:
        """Retrieve historical feature observations for a specific pod in a namespace within N seconds."""
        cutoff = time.time() - seconds
        rows = self.backend.fetchall(
            """
            SELECT * FROM feature_observations
            WHERE namespace = ? AND pod = ? AND timestamp >= ?
            ORDER BY timestamp ASC
            """,
            (namespace, pod, cutoff),
        )
        results = []
        for row in rows:
            results.append(
                PodFeatures(
                    pod=row["pod"],
                    namespace=row["namespace"],
                    cpu_current=row["cpu_current"],
                    cpu_average=row["cpu_average"],
                    cpu_max=row["cpu_max"],
                    cpu_min=row["cpu_min"],
                    cpu_trend=row["cpu_trend"],
                    memory_current=row["memory_current"],
                    memory_average=row["memory_average"],
                    memory_max=row["memory_max"],
                    memory_min=row["memory_min"],
                    memory_trend=row["memory_trend"],
                    restart_count=row["restart_count"] or 0,
                )
            )
        return results

    def delete_old_features(self, retention_days: int = 7) -> int:
        """Purge feature observations older than the retention period."""
        cutoff = time.time() - (retention_days * 86400)
        deleted = self.backend.execute("DELETE FROM feature_observations WHERE timestamp < ?", (cutoff,))
        if deleted > 0:
            logger.info(f"Purged {deleted} historical feature observations older than {retention_days} days.")

        try:
            kubeguard_feature_store_records.set(self.count_features())
        except Exception:
            pass
        return deleted


