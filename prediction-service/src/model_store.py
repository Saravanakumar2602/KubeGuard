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


MAX_MODEL_SIZE_BYTES = 100 * 1024 * 1024  # 100 MB maximum model artifact payload size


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

        if not self.backend:
            from storage.sqlite_backend import SQLiteBackend
            from storage.migrations import MigrationManager
            db_file = self.model_path + ".db"
            self.backend = SQLiteBackend(db_path=db_file)
            MigrationManager(self.backend).initialize_schema()

        # Artifact store selection
        if artifact_store:
            self.artifact_store = artifact_store
        else:
            self.artifact_store = DatabaseBlobStore(self.backend)

        # Registry selection
        if registry:
            self.registry = registry
        else:
            self.registry = ModelRegistry(self.backend, self.artifact_store)

    def exists(self) -> bool:
        """Return True if an ACTIVE model artifact exists in the registry or disk."""
        active = self.registry.get_active_model()
        if active:
            return self.artifact_store.exists(active.model_version)
        return os.path.exists(self.model_path)

    def verify_integrity(self) -> bool:
        """Verify SHA-256 checksum integrity of the active model artifact."""
        active = self.registry.get_active_model()
        if active:
            return self.registry.verify_artifact_integrity(active.model_version)
        if os.path.exists(self.model_path):
            try:
                payload = joblib.load(self.model_path)
                return isinstance(payload, dict) and "model" in payload and "metadata" in payload
            except Exception:
                return False
        return False

    def save_model(
        self,
        model: IsolationForest,
        training_sample_count: int,
        model_source: str = "historical",
        model_version: Optional[int] = None,
        status: str = ModelState.ACTIVE.value,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Atomically serialize model artifact, compute SHA-256 checksum, and register in ModelRegistry.

        Args:
            model: Fitted IsolationForest scikit-learn model object.
            training_sample_count: Number of observations used to fit the model.
            model_source: Source of training data ('bootstrap' or 'historical').
            model_version: Explicit model generation version number.
            status: Target ModelState for the model.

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

            meta = {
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
            if metadata:
                meta.update(metadata)

            payload = {
                "model": model,
                "metadata": meta,
            }

            # Serialize to in-memory bytes
            buf = io.BytesIO()
            joblib.dump(payload, buf)
            payload_bytes = buf.getvalue()

            # Atomic publication in registry & artifact store
            self.registry.register_model(
                version=version,
                metadata=meta,
                artifact_bytes=payload_bytes,
                status=status,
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
            return meta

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

                if len(payload_bytes) > MAX_MODEL_SIZE_BYTES:
                    logger.error(f"Active model version v{ver} payload size ({len(payload_bytes)} bytes) exceeds maximum limit ({MAX_MODEL_SIZE_BYTES} bytes). Refusing to load.")
                    kubeguard_model_load_total.labels(result="failure").inc()
                    return None, None


                # 3. Deserialize and validate schema
                try:
                    import warnings
                    with warnings.catch_warnings(record=True) as w:
                        warnings.simplefilter("always")
                        payload = joblib.load(io.BytesIO(payload_bytes))
                        for warning in w:
                            logger.info(f"Model load warning for v{ver}: {warning.message}")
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
                    import warnings
                    with warnings.catch_warnings(record=True) as w:
                        warnings.simplefilter("always")
                        payload = joblib.load(self.model_path)
                        for warning in w:
                            logger.info(f"Fallback model load warning: {warning.message}")
                    if isinstance(payload, dict) and "model" in payload and "metadata" in payload:
                        logger.info(f"Loaded disk fallback model from {self.model_path}")
                        kubeguard_model_load_total.labels(result="success").inc()

                        # Auto-register disk fallback model into database registry so persistence tables are populated
                        # Double-check that no active model exists or was promoted concurrently
                        if self.registry.get_active_model() is None:
                            try:
                                disk_meta = payload["metadata"]
                                ver = disk_meta.get("model_version", 1)
                                buf = io.BytesIO()
                                joblib.dump(payload, buf)
                                raw_bytes = buf.getvalue()
                                self.registry.register_model(
                                    version=ver,
                                    metadata=disk_meta,
                                    artifact_bytes=raw_bytes,
                                    status=ModelState.ACTIVE.value,
                                    promoted_by="disk-fallback-loader",
                                )
                                logger.info(f"Auto-registered disk fallback model v{ver} into database ModelRegistry as ACTIVE.")
                            except Exception as reg_err:
                                logger.warning(f"Could not auto-register disk fallback model in database registry: {reg_err}")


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
