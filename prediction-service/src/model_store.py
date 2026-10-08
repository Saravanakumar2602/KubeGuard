"""Model persistence layer for Isolation Forest artifacts integrated with Centralized Model Registry."""

from __future__ import annotations

import io
import os
import sys
import time
import logging
import threading
from typing import Any, Dict, Optional, Tuple

import joblib
from sklearn.ensemble import IsolationForest

logger = logging.getLogger("kubeguard-model-store")

DEFAULT_FEATURE_NAMES = [
    "cpu_current",
    "cpu_average",
    "cpu_max",
    "cpu_min",
    "cpu_trend",
    "memory_current",
    "memory_average",
    "memory_max",
    "memory_min",
    "memory_trend",
    "restart_count",
]


from metrics import kubeguard_model_load_total
from storage.database import DatabaseBackend
from storage.artifact_store import ModelArtifactStore, LocalArtifactStore, DatabaseBlobStore
from model_registry import ModelRegistry, ModelState, CURRENT_FEATURE_SCHEMA_VERSION


class ModelStore:
    """Manages model artifact serialization, loading, registry metadata tracking, and checksum verification."""

    def __init__(
        self,
        model_path: Optional[str] = None,
        backend: Optional[DatabaseBackend] = None,
        registry: Optional[ModelRegistry] = None,
        artifact_store: Optional[ModelArtifactStore] = None,
    ) -> None:
        """Initialize ModelStore with path, database backend, model registry, and artifact store."""
        if model_path:
            self.model_path = model_path
        else:
            self.model_path = os.environ.get(
                "MODEL_PATH", "/data/kubeguard-isolation-forest.joblib"
            )

        self.meta_path = self.model_path + ".json"
        self.backend = backend
        self._lock = threading.Lock()

        # Artifact store selection
        if artifact_store:
            self.artifact_store = artifact_store
        elif self.backend and self.backend.backend_type == "postgresql":
            self.artifact_store = DatabaseBlobStore(self.backend)
        elif self.backend:
            # For SQLite, use DatabaseBlobStore for HA consistency across stores
            self.artifact_store = DatabaseBlobStore(self.backend)
        else:
            base_dir = os.path.dirname(os.path.abspath(self.model_path)) or "."
            self.artifact_store = LocalArtifactStore(base_dir)

        # Registry selection
        if registry:
            self.registry = registry
        elif self.backend:
            self.registry = ModelRegistry(self.backend, self.artifact_store)
        else:
            # Dummy in-memory registry fallback when DB is uninitialized
            from storage.sqlite_backend import SQLiteBackend
            dummy_backend = SQLiteBackend(db_path=":memory:")
            from storage.migrations import MigrationManager
            MigrationManager(dummy_backend).initialize_schema()
            self.registry = ModelRegistry(dummy_backend, self.artifact_store)

    def exists(self) -> bool:
        """Return True if an ACTIVE model artifact exists in the registry or disk."""
        active = self.registry.get_active_model()
        if active:
            return self.artifact_store.exists(active.model_version)
        return os.path.exists(self.model_path)

    def save_model(
        self,
        model: IsolationForest,
        training_sample_count: int,
        model_source: str = "historical",
        model_version: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Atomically serialize model artifact, compute SHA-256 checksum, and register in ModelRegistry.

        Args:
            model: Fitted IsolationForest scikit-learn model object.
            training_sample_count: Number of observations used to fit the model.
            model_source: Source of training data ('bootstrap' or 'historical').
            model_version: Explicit model generation version number.

        Returns:
            The metadata dictionary saved alongside the model artifact.
        """
        with self._lock:
            # Determine next version
            if model_version is not None:
                version = model_version
            else:
                active_rec = self.registry.get_active_model()
                if active_rec:
                    version = active_rec.model_version + 1
                else:
                    latest = self.registry.list_models(limit=1)
                    version = (latest[0].model_version + 1) if latest else 1

            metadata = {
                "model_version": version,
                "trained_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "trained_at_timestamp": time.time(),
                "training_sample_count": training_sample_count,
                "model_source": model_source,
                "contamination": getattr(model, "contamination", 0.05),
                "random_state": getattr(model, "random_state", 42),
                "feature_names": DEFAULT_FEATURE_NAMES,
                "feature_schema_version": CURRENT_FEATURE_SCHEMA_VERSION,
                "algorithm": "IsolationForest",
            }

            payload = {
                "model": model,
                "metadata": metadata,
            }

            # Serialize to in-memory bytes
            buf = io.BytesIO()
            joblib.dump(payload, buf)
            payload_bytes = buf.getvalue()

            # Atomic publication in registry & artifact store
            self.registry.register_model(
                version=version,
                metadata=metadata,
                artifact_bytes=payload_bytes,
                status=ModelState.ACTIVE.value,
                promoted_by="worker",
            )

            # Local disk backup for backwards compatibility
            try:
                model_dir = os.path.dirname(os.path.abspath(self.model_path))
                if model_dir and not os.path.exists(model_dir):
                    os.makedirs(model_dir, exist_ok=True)
                temp_path = self.model_path + ".tmp"
                with open(temp_path, "wb") as f:
                    f.write(payload_bytes)
                os.replace(temp_path, self.model_path)
            except Exception as disk_err:
                logger.warning(f"Failed to save local model disk backup: {disk_err}")

            logger.info(
                f"Successfully saved and published model v{version} (source={model_source}, samples={training_sample_count})."
            )
            return metadata

    def load_model(self) -> Tuple[Optional[IsolationForest], Optional[Dict[str, Any]]]:
        """Load serialized active model and metadata from registry or disk fallback.

        Returns:
            Tuple of (IsolationForest model object, metadata dict). Returns (None, None) if missing or invalid.
        """
        with self._lock:
            active_record = self.registry.get_active_model()
            if active_record:
                ver = active_record.model_version
                # 1. Check artifact checksum integrity
                if not self.registry.verify_artifact_integrity(ver):
                    logger.error(f"Checksum verification failed for active model v{ver}. Refusing to load.")
                    kubeguard_model_load_total.labels(result="failure").inc()
                    return None, None

                # 2. Retrieve artifact bytes
                payload_bytes, _ = self.artifact_store.get_artifact(ver)
                if not payload_bytes:
                    logger.error(f"Active model version v{ver} binary artifact missing in artifact store.")
                    kubeguard_model_load_total.labels(result="missing").inc()
                    return None, None

                # 3. Deserialize and validate schema
                try:
                    payload = joblib.load(io.BytesIO(payload_bytes))
                    if isinstance(payload, dict) and "model" in payload and "metadata" in payload:
                        feat_schema = payload["metadata"].get("feature_schema_version", CURRENT_FEATURE_SCHEMA_VERSION)
                        if feat_schema != CURRENT_FEATURE_SCHEMA_VERSION:
                            logger.error(f"Incompatible feature schema '{feat_schema}' in model v{ver}.")
                            kubeguard_model_load_total.labels(result="failure").inc()
                            return None, None

                        logger.info(
                            f"Loaded active model version v{ver} from registry "
                            f"(source={payload['metadata'].get('model_source')}, samples={payload['metadata'].get('training_sample_count')})"
                        )
                        kubeguard_model_load_total.labels(result="success").inc()
                        return payload["model"], payload["metadata"]
                    else:
                        logger.warning(f"Corrupted model structure in registry v{ver}.")
                        kubeguard_model_load_total.labels(result="failure").inc()
                        return None, None
                except Exception as e:
                    logger.error(f"Error loading model artifact v{ver} from registry: {e}")
                    kubeguard_model_load_total.labels(result="failure").inc()
                    return None, None

            # Fallback to local disk file if registry has no active model yet
            if os.path.exists(self.model_path):
                try:
                    payload = joblib.load(self.model_path)
                    if isinstance(payload, dict) and "model" in payload and "metadata" in payload:
                        logger.info(f"Loaded disk fallback model from {self.model_path}")
                        kubeguard_model_load_total.labels(result="success").inc()
                        return payload["model"], payload["metadata"]
                except Exception as disk_e:
                    logger.error(f"Error loading fallback model from {self.model_path}: {disk_e}")
                    kubeguard_model_load_total.labels(result="failure").inc()
                    return None, None

            kubeguard_model_load_total.labels(result="missing").inc()
            return None, None

    def get_metadata(self) -> Optional[Dict[str, Any]]:
        """Read active model metadata without deserializing full model pipeline."""
        active = self.registry.get_active_model()
        if active:
            return active.to_dict()
        _, meta = self.load_model()
        return meta

    def _read_metadata_file(self) -> Optional[Dict[str, Any]]:
        return self.get_metadata()
