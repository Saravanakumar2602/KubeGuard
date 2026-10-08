"""Bounded local event buffer for KubeGuard cluster agents during Fleet Hub disconnections."""

from __future__ import annotations

import os
import time
import json
import sqlite3
import logging
import threading
from typing import List, Dict, Any, Optional

logger = logging.getLogger("kubeguard-fleet-buffer")


class LocalEventBuffer:
    """Thread-safe bounded FIFO SQLite buffer for offline telemetry and incident payloads."""

    def __init__(self, db_path: str = "fleet_buffer.db", max_events: int = 10000) -> None:
        self.db_path = db_path
        self.max_events = max_events
        self._lock = threading.Lock()
        self._init_db()

    def _init_db(self) -> None:
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            try:
                conn.execute("""
                CREATE TABLE IF NOT EXISTS buffered_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    sequence_num INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """)
                conn.commit()
            finally:
                conn.close()

    def push_event(self, event_type: str, sequence_num: int, payload: Dict[str, Any]) -> bool:
        """Enqueue an event payload into local buffer. Evicts oldest entries if buffer exceeds max_events."""
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            try:
                # Check current count
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM buffered_events;")
                count = cur.fetchone()[0]

                if count >= self.max_events:
                    # Enforce FIFO bound by deleting oldest entries
                    evict_count = (count - self.max_events) + 1
                    cur.execute("DELETE FROM buffered_events WHERE id IN (SELECT id FROM buffered_events ORDER BY id ASC LIMIT ?);", (evict_count,))
                    logger.warning(f"Buffer max size ({self.max_events}) exceeded. Evicted {evict_count} oldest event(s).")

                cur.execute(
                    "INSERT INTO buffered_events (event_type, sequence_num, payload_json, created_at) VALUES (?, ?, ?, ?);",
                    (event_type, sequence_num, json.dumps(payload), time.time()),
                )
                conn.commit()
                return True
            except Exception as e:
                logger.error(f"Failed to push event to local buffer: {e}")
                return False
            finally:
                conn.close()

    def peek_batch(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Retrieve up to limit oldest buffered events without deleting them."""
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            try:
                cur = conn.cursor()
                cur.execute("SELECT id, event_type, sequence_num, payload_json, created_at FROM buffered_events ORDER BY id ASC LIMIT ?;", (limit,))
                rows = cur.fetchall()
                results = []
                for r in rows:
                    try:
                        p = json.loads(r[3])
                    except Exception:
                        p = {}
                    results.append({
                        "id": r[0],
                        "event_type": r[1],
                        "sequence_num": r[2],
                        "payload": p,
                        "created_at": r[4],
                    })
                return results
            finally:
                conn.close()

    def ack_batch(self, max_id: int) -> int:
        """Acknowledge and delete all buffered events up to and including max_id."""
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            try:
                cur = conn.cursor()
                cur.execute("DELETE FROM buffered_events WHERE id <= ?;", (max_id,))
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    def size(self) -> int:
        """Return current number of buffered events in the local queue."""
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            try:
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM buffered_events;")
                return cur.fetchone()[0]
            finally:
                conn.close()

    def clear(self) -> None:
        """Purge all entries from the local buffer."""
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            try:
                conn.execute("DELETE FROM buffered_events;")
                conn.commit()
            finally:
                conn.close()
