"""Centralized Model Registry and Lifecycle Manager for KubeGuard AI."""

from __future__ import annotations

import time
import logging
from enum import Enum
from dataclasses import dataclass, asdict
from typing import List, Optional, Dict, Any, Tuple

from storage.database import DatabaseBackend
from storage.artifact_store import ModelArtifactStore, compute_checksum

logger = logging.getLogger("kubeguard-model-registry")

CURRENT_FEATURE_SCHEMA_VERSION = "v1"
DEFAULT_ALGORITHM = "IsolationForest"


class ModelState(str, Enum):
    """Enumeration of model lifecycle states."""

    TRAINING = "TRAINING"
    VALIDATED = "VALIDATED"
    ACTIVE = "ACTIVE"
    SUPERSEDED = "SUPERSEDED"
    FAILED = "FAILED"
    ROLLED_BACK = "ROLLED_BACK"


@dataclass
class ModelVersionRecord:
    """Metadata container for a registered model version."""

    model_version: int
    status: str
    feature_schema_version: str
    algorithm: str
    trained_at: str
    trained_at_timestamp: float
    training_sample_count: int
    model_source: str
    contamination: float
    random_state: int
    feature_names: List[str]
    artifact_checksum: str
    artifact_size: int
    artifact_path: str
    created_at: float
    updated_at: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ModelRegistry:
    """Repository layer for versioned model metadata, atomic state transitions, and artifact verification."""

    def __init__(self, backend: DatabaseBackend, artifact_store: ModelArtifactStore) -> None:
        self.backend = backend
        self.artifact_store = artifact_store

    def register_model(
        self,
        version: int,
        metadata: Dict[str, Any],
        artifact_bytes: bytes,
        status: str = ModelState.VALIDATED.value,
        promoted_by: str = "worker",
    ) -> ModelVersionRecord:
        """Atomically store binary artifact, compute SHA-256, and register model metadata."""
        checksum = self.artifact_store.save_artifact(version, artifact_bytes)
        size = len(artifact_bytes)
        now = time.time()

        trained_at = metadata.get("trained_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        trained_at_ts = metadata.get("trained_at_timestamp", now)
        sample_count = metadata.get("training_sample_count", 0)
        source = metadata.get("model_source", "historical")
        feat_names = metadata.get("feature_names", [])
        if isinstance(feat_names, list):
            feat_str = ",".join(feat_names)
        else:
            feat_str = str(feat_names)

        feat_schema = metadata.get("feature_schema_version", CURRENT_FEATURE_SCHEMA_VERSION)
        algo = metadata.get("algorithm", DEFAULT_ALGORITHM)

        # Initial insert uses VALIDATED if promoting to ACTIVE, else status
        initial_status = ModelState.VALIDATED.value if status == ModelState.ACTIVE.value else status

        query_upsert = """
        INSERT INTO model_versions (
            model_version, status, feature_schema_version, algorithm, trained_at,
            trained_at_timestamp, training_sample_count, model_source, contamination,
            random_state, feature_names, artifact_checksum, artifact_size, artifact_path,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        self.backend.execute(
            query_upsert,
            (
                version,
                initial_status,
                feat_schema,
                algo,
                trained_at,
                trained_at_ts,
                sample_count,
                source,
                0.05,
                42,
                feat_str,
                checksum,
                size,
                f"model-v{version}.joblib",
                now,
                now,
            ),
        )

        record = ModelVersionRecord(
            model_version=version,
            status=initial_status,
            feature_schema_version=feat_schema,
            algorithm=algo,
            trained_at=trained_at,
            trained_at_timestamp=trained_at_ts,
            training_sample_count=sample_count,
            model_source=source,
            contamination=0.05,
            random_state=42,
            feature_names=feat_names if isinstance(feat_names, list) else feat_str.split(","),
            artifact_checksum=checksum,
            artifact_size=size,
            artifact_path=f"model-v{version}.joblib",
            created_at=now,
            updated_at=now,
        )

        if status == ModelState.ACTIVE.value:
            self.promote_model(version, promoted_by=promoted_by)

        logger.info(f"Registered model v{version} (status={status}, SHA256={checksum[:8]}..., samples={sample_count}).")
        return self.get_model(version) or record

    def promote_model(self, version: int, promoted_by: str = "orchestrator") -> bool:
        """Transactionally promote model version to ACTIVE state and mark previous ACTIVE model as SUPERSEDED."""
        record = self.get_model(version)
        if not record:
            logger.error(f"Cannot promote version {version}: Model version not found in registry.")
            return False

        if record.feature_schema_version != CURRENT_FEATURE_SCHEMA_VERSION:
            logger.error(
                f"Cannot promote version {version}: Feature schema '{record.feature_schema_version}' "
                f"does not match current required schema '{CURRENT_FEATURE_SCHEMA_VERSION}'."
            )
            return False

        # Verify artifact checksum integrity before promoting
        if not self.verify_artifact_integrity(version):
            logger.error(f"Cannot promote version {version}: Artifact checksum validation failed.")
            self.backend.execute(
                "UPDATE model_versions SET status = ?, updated_at = ? WHERE model_version = ?",
                (ModelState.FAILED.value, time.time(), version),
            )
            return False

        now = time.time()
        # Mark all current ACTIVE versions as SUPERSEDED except target version
        self.backend.execute(
            "UPDATE model_versions SET status = ?, updated_at = ? WHERE status = ? AND model_version != ?",
            (ModelState.SUPERSEDED.value, now, ModelState.ACTIVE.value, version),
        )

        # Mark target version as ACTIVE
        self.backend.execute(
            "UPDATE model_versions SET status = ?, updated_at = ? WHERE model_version = ?",
            (ModelState.ACTIVE.value, now, version),
        )

        # Update active_model singleton table (id=1)
        if self.backend.backend_type == "postgresql":
            sql_active = """
            INSERT INTO active_model (id, model_version, promoted_at, promoted_by)
            VALUES (1, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                model_version = EXCLUDED.model_version,
                promoted_at = EXCLUDED.promoted_at,
                promoted_by = EXCLUDED.promoted_by
            """
            self.backend.execute(sql_active, (version, now, promoted_by))
        else:
            sql_active = """
            INSERT OR REPLACE INTO active_model (id, model_version, promoted_at, promoted_by)
            VALUES (1, ?, ?, ?)
            """
            self.backend.execute(sql_active, (version, now, promoted_by))

        logger.info(f"Successfully promoted model version v{version} to ACTIVE (Promoted by: {promoted_by}).")
        return True

    def rollback_model(self, target_version: Optional[int] = None, operator: str = "admin") -> Optional[int]:
        """Rollback active model to previous valid version or specific target version."""
        current_active = self.get_active_model()

        if target_version is not None:
            candidate_ver = target_version
        else:
            # Find most recent previous SUPERSEDED model version
            query = """
            SELECT model_version FROM model_versions
            WHERE status = ? AND feature_schema_version = ?
            ORDER BY model_version DESC LIMIT 1
            """
            row = self.backend.fetchone(query, (ModelState.SUPERSEDED.value, CURRENT_FEATURE_SCHEMA_VERSION))
            if not row:
                logger.warning("No candidate SUPERSEDED model version available for rollback.")
                return None
            candidate_ver = int(row["model_version"])

        if current_active and current_active.model_version == candidate_ver:
            logger.info(f"Model v{candidate_ver} is already ACTIVE.")
            return candidate_ver

        success = self.promote_model(candidate_ver, promoted_by=f"rollback-by-{operator}")
        if success:
            if current_active:
                self.backend.execute(
                    "UPDATE model_versions SET status = ?, updated_at = ? WHERE model_version = ?",
                    (ModelState.ROLLED_BACK.value, time.time(), current_active.model_version),
                )
            logger.info(f"Successfully rolled back active model to version v{candidate_ver}.")
            return candidate_ver

        logger.error(f"Failed to rollback active model to version v{candidate_ver}.")
        return None

    def get_active_model(self) -> Optional[ModelVersionRecord]:
        """Retrieve the currently ACTIVE ModelVersionRecord."""
        query = "SELECT model_version FROM active_model WHERE id = 1"
        row = self.backend.fetchone(query)
        if row and row.get("model_version"):
            return self.get_model(int(row["model_version"]))

        # Fallback query by status
        row_status = self.backend.fetchone(
            "SELECT * FROM model_versions WHERE status = ? ORDER BY model_version DESC LIMIT 1",
            (ModelState.ACTIVE.value,),
        )
        if row_status:
            return self._row_to_record(row_status)
        return None

    def get_model(self, version: int) -> Optional[ModelVersionRecord]:
        """Retrieve ModelVersionRecord for specific version."""
        row = self.backend.fetchone("SELECT * FROM model_versions WHERE model_version = ?", (version,))
        if row:
            return self._row_to_record(row)
        return None

    def list_models(self, limit: int = 50) -> List[ModelVersionRecord]:
        """List model version records ordered by model_version descending."""
        rows = self.backend.fetchall("SELECT * FROM model_versions ORDER BY model_version DESC LIMIT ?", (limit,))
        return [self._row_to_record(r) for r in rows]

    def verify_artifact_integrity(self, version: int) -> bool:
        """Verify binary artifact integrity against stored SHA-256 checksum."""
        record = self.get_model(version)
        if not record:
            return False

        payload_bytes, _ = self.artifact_store.get_artifact(version)
        if not payload_bytes:
            logger.error(f"Model artifact for version {version} is missing from artifact store.")
            return False

        calc_checksum = compute_checksum(payload_bytes)
        if calc_checksum != record.artifact_checksum:
            logger.error(
                f"Checksum mismatch for model v{version}: expected {record.artifact_checksum}, got {calc_checksum}."
            )
            return False

        return True

    def _row_to_record(self, r: dict) -> ModelVersionRecord:
        feat_raw = r.get("feature_names", "")
        feat_list = feat_raw.split(",") if isinstance(feat_raw, str) and feat_raw else []

        return ModelVersionRecord(
            model_version=int(r["model_version"]),
            status=r["status"],
            feature_schema_version=r.get("feature_schema_version", CURRENT_FEATURE_SCHEMA_VERSION),
            algorithm=r.get("algorithm", DEFAULT_ALGORITHM),
            trained_at=r.get("trained_at", ""),
            trained_at_timestamp=float(r.get("trained_at_timestamp", 0.0)),
            training_sample_count=int(r.get("training_sample_count", 0)),
            model_source=r.get("model_source", "historical"),
            contamination=float(r.get("contamination", 0.05)),
            random_state=int(r.get("random_state", 42)),
            feature_names=feat_list,
            artifact_checksum=r.get("artifact_checksum", ""),
            artifact_size=int(r.get("artifact_size", 0)),
            artifact_path=r.get("artifact_path", f"model-v{r['model_version']}.joblib"),
            created_at=float(r.get("created_at", 0.0)),
            updated_at=float(r.get("updated_at", 0.0)),
        )
