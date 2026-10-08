"""Abstract Base Class for KubeGuard Database Backends."""

from __future__ import annotations

import abc
import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("kubeguard-storage-database")


class DatabaseBackend(abc.ABC):
    """Abstract interface defining operations for KubeGuard database backends."""

    @property
    @abc.abstractmethod
    def backend_type(self) -> str:
        """Return the database backend identifier string ('sqlite' or 'postgresql')."""
        pass

    @abc.abstractmethod
    def is_healthy(self) -> bool:
        """Return True if the database is reachable and responsive."""
        pass

    @abc.abstractmethod
    def execute(self, query: str, params: Tuple[Any, ...] = ()) -> int:
        """Execute a DML/DDL statement and return affected row count."""
        pass

    @abc.abstractmethod
    def fetchall(self, query: str, params: Tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
        """Execute a query and return all matching rows as dictionaries."""
        pass

    @abc.abstractmethod
    def fetchone(self, query: str, params: Tuple[Any, ...] = ()) -> Optional[Dict[str, Any]]:
        """Execute a query and return a single matching row as a dictionary or None."""
        pass

    @abc.abstractmethod
    def acquire_lock(self, lock_key: str, owner_id: str, ttl_seconds: float = 60.0) -> bool:
        """Acquire a distributed lock with TTL. Returns True if acquired successfully."""
        pass

    @abc.abstractmethod
    def release_lock(self, lock_key: str, owner_id: str) -> bool:
        """Release a previously acquired distributed lock. Returns True if released."""
        pass

    @abc.abstractmethod
    def reclaim_stale_locks(self, now: Optional[float] = None) -> int:
        """Purge or reclaim all expired distributed locks across the system. Returns reclaimed count."""
        pass

    @abc.abstractmethod
    def close(self) -> None:
        """Close database connections and cleanup resources."""
        pass
