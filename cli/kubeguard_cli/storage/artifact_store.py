"""Artifact Store abstraction for model binary persistence across local disk and database blob backends."""

from __future__ import annotations

import abc
import os
import time
import hashlib
import logging
from typing import Optional, Tuple
try:
    from kubeguard_cli.storage.database import DatabaseBackend
except ImportError:
    from storage.database import DatabaseBackend

logger = logging.getLogger("kubeguard-artifact-store")


def compute_checksum(data: bytes) -> str:
    """Calculate SHA-256 hex digest for binary data."""
    return hashlib.sha256(data).hexdigest()


class ModelArtifactStore(abc.ABC):
    """Abstract interface for model binary artifact storage and checksum validation."""

    @abc.abstractmethod
    def save_artifact(self, model_version: int, payload_bytes: bytes) -> str:
        """Store binary artifact bytes and return SHA-256 checksum string."""
        pass

    @abc.abstractmethod
    def get_artifact(self, model_version: int) -> Tuple[Optional[bytes], Optional[str]]:
        """Retrieve binary artifact bytes and stored SHA-256 checksum for model_version."""
        pass

    @abc.abstractmethod
    def exists(self, model_version: int) -> bool:
        """Check if binary artifact for model_version exists."""
        pass

    @abc.abstractmethod
    def delete_artifact(self, model_version: int) -> bool:
        """Remove binary artifact for model_version."""
        pass


class LocalArtifactStore(ModelArtifactStore):
    """Local filesystem artifact store for single-replica / development environments."""

    def __init__(self, base_dir: str) -> None:
        self.base_dir = os.path.abspath(base_dir)
        if not os.path.exists(self.base_dir):
            os.makedirs(self.base_dir, exist_ok=True)

    def _get_path(self, model_version: int) -> str:
        return os.path.join(self.base_dir, f"model-v{model_version}.joblib")

    def save_artifact(self, model_version: int, payload_bytes: bytes) -> str:
        checksum = compute_checksum(payload_bytes)
        target_path = self._get_path(model_version)
        tmp_path = target_path + ".tmp"

        with open(tmp_path, "wb") as f:
            f.write(payload_bytes)

        os.replace(tmp_path, target_path)
        logger.info(f"Saved local artifact for version {model_version} (SHA256: {checksum[:8]}...) to {target_path}")
        return checksum

    def get_artifact(self, model_version: int) -> Tuple[Optional[bytes], Optional[str]]:
        path = self._get_path(model_version)
        if not os.path.exists(path):
            return None, None

        with open(path, "rb") as f:
            payload_bytes = f.read()

        checksum = compute_checksum(payload_bytes)
        return payload_bytes, checksum

    def exists(self, model_version: int) -> bool:
        return os.path.exists(self._get_path(model_version))

    def delete_artifact(self, model_version: int) -> bool:
        path = self._get_path(model_version)
        if os.path.exists(path):
            try:
                os.remove(path)
                return True
            except OSError as e:
                logger.error(f"Error removing artifact for version {model_version}: {e}")
        return False


class DatabaseBlobStore(ModelArtifactStore):
    """Centralized database BLOB artifact store for PostgreSQL HA & multi-replica environments."""

    def __init__(self, backend: DatabaseBackend) -> None:
        self.backend = backend

    def save_artifact(self, model_version: int, payload_bytes: bytes) -> str:
        checksum = compute_checksum(payload_bytes)
        now = time.time()

        if self.backend.backend_type == "postgresql":
            # For PostgreSQL, use binary parameter
            import psycopg2
            query = """
            INSERT INTO model_artifacts (model_version, checksum, artifact_data, created_at)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (model_version) DO UPDATE SET
                checksum = EXCLUDED.checksum,
                artifact_data = EXCLUDED.artifact_data,
                created_at = EXCLUDED.created_at
            """
            self.backend.execute(query, (model_version, checksum, psycopg2.Binary(payload_bytes), now))
        else:
            # SQLite BLOB
            query = """
            INSERT OR REPLACE INTO model_artifacts (model_version, checksum, artifact_data, created_at)
            VALUES (?, ?, ?, ?)
            """
            self.backend.execute(query, (model_version, checksum, payload_bytes, now))

        logger.info(f"Saved database BLOB artifact for version {model_version} (SHA256: {checksum[:8]}...)")
        return checksum

    def get_artifact(self, model_version: int) -> Tuple[Optional[bytes], Optional[str]]:
        query = "SELECT checksum, artifact_data FROM model_artifacts WHERE model_version = ?"
        row = self.backend.fetchone(query, (model_version,))
        if not row or not row.get("artifact_data"):
            return None, None

        raw_data = row["artifact_data"]
        # Handle PostgreSQL memoryview / bytes conversion
        if isinstance(raw_data, memoryview):
            raw_bytes = bytes(raw_data)
        elif isinstance(raw_data, bytes):
            raw_bytes = raw_data
        else:
            raw_bytes = str(raw_data).encode("utf-8")

        stored_checksum = row.get("checksum", "")
        return raw_bytes, stored_checksum

    def exists(self, model_version: int) -> bool:
        row = self.backend.fetchone("SELECT model_version FROM model_artifacts WHERE model_version = ?", (model_version,))
        return row is not None

    def delete_artifact(self, model_version: int) -> bool:
        rows = self.backend.execute("DELETE FROM model_artifacts WHERE model_version = ?", (model_version,))
        return rows > 0
