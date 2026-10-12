"""Centralized Model Registry and Lifecycle Manager for KubeGuard AI."""

from __future__ import annotations

import time
import uuid
import json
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
    CANDIDATE = "CANDIDATE"
    CANARY = "CANARY"
    ACTIVE = "ACTIVE"
    SUPERSEDED = "SUPERSEDED"
    FAILED = "FAILED"
    ROLLED_BACK = "ROLLED_BACK"


@dataclass
class TrainingRunRecord:
    """Metadata container for a training run execution."""

    run_id: str
    status: str
    started_at: float
    completed_at: Optional[float]
    triggered_by: str
    training_window_start: Optional[float]
    training_window_end: Optional[float]
    sample_count: int
    feature_schema_version: str
    model_version: Optional[int]
    failure_reason: Optional[str]
    created_at: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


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
    """Repository layer for versioned model metadata, atomic state transitions, training runs, evaluations, and audit logs."""

    def __init__(
        self,
        backend: DatabaseBackend,
        artifact_store: ModelArtifactStore,
        promotion_cooldown_seconds: float = 0.0,
    ) -> None:
        self.backend = backend
        self.artifact_store = artifact_store
        self.promotion_cooldown_seconds = promotion_cooldown_seconds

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

        # Initial insert uses status passed in (e.g., CANDIDATE or VALIDATED)
        initial_status = ModelState.VALIDATED.value if status == ModelState.ACTIVE.value else status

        if self.backend.backend_type == "postgresql":
            query_upsert = """
            INSERT INTO model_versions (
                model_version, status, feature_schema_version, algorithm, trained_at,
                trained_at_timestamp, training_sample_count, model_source, contamination,
                random_state, feature_names, artifact_checksum, artifact_size, artifact_path,
                created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (model_version) DO UPDATE SET
                status = EXCLUDED.status,
                feature_schema_version = EXCLUDED.feature_schema_version,
                algorithm = EXCLUDED.algorithm,
                trained_at = EXCLUDED.trained_at,
                trained_at_timestamp = EXCLUDED.trained_at_timestamp,
                training_sample_count = EXCLUDED.training_sample_count,
                model_source = EXCLUDED.model_source,
                contamination = EXCLUDED.contamination,
                random_state = EXCLUDED.random_state,
                feature_names = EXCLUDED.feature_names,
                artifact_checksum = EXCLUDED.artifact_checksum,
                artifact_size = EXCLUDED.artifact_size,
                artifact_path = EXCLUDED.artifact_path,
                updated_at = EXCLUDED.updated_at
            """
        else:
            query_upsert = """
            INSERT INTO model_versions (
                model_version, status, feature_schema_version, algorithm, trained_at,
                trained_at_timestamp, training_sample_count, model_source, contamination,
                random_state, feature_names, artifact_checksum, artifact_size, artifact_path,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (model_version) DO UPDATE SET
                status = EXCLUDED.status,
                feature_schema_version = EXCLUDED.feature_schema_version,
                algorithm = EXCLUDED.algorithm,
                trained_at = EXCLUDED.trained_at,
                trained_at_timestamp = EXCLUDED.trained_at_timestamp,
                training_sample_count = EXCLUDED.training_sample_count,
                model_source = EXCLUDED.model_source,
                contamination = EXCLUDED.contamination,
                random_state = EXCLUDED.random_state,
                feature_names = EXCLUDED.feature_names,
                artifact_checksum = EXCLUDED.artifact_checksum,
                artifact_size = EXCLUDED.artifact_size,
                artifact_path = EXCLUDED.artifact_path,
                updated_at = EXCLUDED.updated_at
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

        self.record_audit_log(
            version,
            action="REGISTER",
            actor=promoted_by,
            reason=f"Registered model v{version} with status={initial_status}",
        )

        if status == ModelState.ACTIVE.value:
            self.promote_model(version, promoted_by=promoted_by, bypass_cooldown=True)

        logger.info(f"Registered model v{version} (status={status}, SHA256={checksum[:8]}..., samples={sample_count}).")
        return self.get_model(version) or record

    def promote_model(self, version: int, promoted_by: str = "orchestrator", bypass_cooldown: bool = False) -> bool:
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
            self.record_audit_log(version, action="REJECT", actor=promoted_by, reason="Artifact SHA-256 checksum mismatch")
            return False

        now = time.time()
        current_active = self.get_active_model()
        prev_ver = current_active.model_version if current_active else None

        # Promotion cooldown check
        if current_active and not bypass_cooldown and not promoted_by.startswith("rollback"):
            elapsed = now - current_active.updated_at
            if elapsed < self.promotion_cooldown_seconds:
                logger.warning(
                    f"Promotion cooldown active ({elapsed:.1f}s < {self.promotion_cooldown_seconds}s). "
                    f"Blocking rapid promotion of model v{version}."
                )
                return False

        # Acquire distributed promotion lock if backend supports locking
        lock_key = "model_promotion_lock"
        lock_owner = f"promote-{version}-{now}"
        acquired = True
        if hasattr(self.backend, "acquire_lock"):
            acquired = self.backend.acquire_lock(lock_key, lock_owner, ttl_seconds=30.0)

        if not acquired:
            logger.warning(f"Simultaneous promotion lock active on another replica. Skipping promotion of v{version}.")
            return False

        try:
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

            self.record_audit_log(
                version,
                action="PROMOTE",
                actor=promoted_by,
                reason=f"Promoted model v{version} to ACTIVE",
                previous_version=prev_ver,
                new_version=version,
            )

            logger.info(f"Successfully promoted model version v{version} to ACTIVE (Promoted by: {promoted_by}).")
            return True
        finally:
            if hasattr(self.backend, "release_lock"):
                self.backend.release_lock(lock_key, lock_owner)

    def rollback_model(self, target_version: Optional[int] = None, operator: str = "admin", reason: Optional[str] = None) -> Optional[int]:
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

        success = self.promote_model(candidate_ver, promoted_by=f"rollback-by-{operator}", bypass_cooldown=True)
        if success:
            if current_active:
                self.backend.execute(
                    "UPDATE model_versions SET status = ?, updated_at = ? WHERE model_version = ?",
                    (ModelState.ROLLED_BACK.value, time.time(), current_active.model_version),
                )
            self.record_audit_log(
                candidate_ver,
                action="ROLLBACK",
                actor=operator,
                reason=f"Rolled back active model to v{candidate_ver}",
                previous_version=current_active.model_version if current_active else None,
                new_version=candidate_ver,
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

    # -------------------------------------------------------------
    # Training Run Governance Methods
    # -------------------------------------------------------------
    # -------------------------------------------------------------
    # Training Run Governance Methods
    # -------------------------------------------------------------
    def create_training_run(
        self,
        run_id: Optional[str] = None,
        triggered_by: str = "scheduler",
        sample_count: int = 0,
        training_window_minutes: Optional[int] = None,
        feature_schema_version: str = CURRENT_FEATURE_SCHEMA_VERSION,
        **kwargs,
    ) -> str:
        if not run_id:
            run_id = f"run-{uuid.uuid4().hex[:12]}"
        now = time.time()
        sql = """
        INSERT INTO training_runs (
            run_id, status, started_at, triggered_by, sample_count, feature_schema_version, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """
        self.backend.execute(sql, (run_id, "RUNNING", now, triggered_by, sample_count, feature_schema_version, now))
        return run_id

    def update_training_run(
        self,
        run_id: str,
        status: str,
        model_version: Optional[int] = None,
        failure_reason: Optional[str] = None,
        sample_count: Optional[int] = None,
    ) -> None:
        now = time.time()
        sql = """
        UPDATE training_runs
        SET status = ?, completed_at = ?, model_version = COALESCE(?, model_version),
            failure_reason = COALESCE(?, failure_reason), sample_count = COALESCE(?, sample_count)
        WHERE run_id = ?
        """
        self.backend.execute(sql, (status, now, model_version, failure_reason, sample_count, run_id))

    def list_training_runs(self, limit: int = 20) -> List[TrainingRunRecord]:
        rows = self.backend.fetchall("SELECT * FROM training_runs ORDER BY id DESC LIMIT ?", (limit,))
        res = []
        for r in rows:
            res.append(
                TrainingRunRecord(
                    run_id=r["run_id"],
                    status=r["status"],
                    started_at=float(r["started_at"]),
                    completed_at=float(r["completed_at"]) if r.get("completed_at") else None,
                    triggered_by=r["triggered_by"],
                    training_window_start=float(r["training_window_start"]) if r.get("training_window_start") else None,
                    training_window_end=float(r["training_window_end"]) if r.get("training_window_end") else None,
                    sample_count=int(r.get("sample_count", 0)),
                    feature_schema_version=r.get("feature_schema_version", CURRENT_FEATURE_SCHEMA_VERSION),
                    model_version=int(r["model_version"]) if r.get("model_version") else None,
                    failure_reason=r.get("failure_reason"),
                    created_at=float(r.get("created_at", 0.0)),
                )
            )
        return res

    def get_training_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        row = self.backend.fetchone("SELECT * FROM training_runs WHERE run_id = ?", (run_id,))
        if row:
            return dict(row)
        return None

    def acquire_promotion_lock(self, holder: str = "node1", ttl_seconds: float = 30.0) -> bool:
        if hasattr(self.backend, "acquire_lock"):
            return self.backend.acquire_lock("model_promotion_lock", holder, ttl_seconds=ttl_seconds)
        return True

    def release_promotion_lock(self, holder: str = "node1") -> bool:
        if hasattr(self.backend, "release_lock"):
            return self.backend.release_lock("model_promotion_lock", holder)
        return True

    # -------------------------------------------------------------
    # Evaluation & Audit Persistence Methods
    # -------------------------------------------------------------
    def record_evaluation(
        self,
        eval_record_dict: Optional[Dict[str, Any]] = None,
        model_version: Optional[int] = None,
        baseline_model_version: Optional[int] = None,
        evaluation_window_minutes: Optional[float] = None,
        sample_count: int = 0,
        metrics: Optional[Dict[str, Any]] = None,
        result: str = "PASS",
        **kwargs,
    ) -> str:
        if eval_record_dict is None:
            metrics_dict = metrics or {}
            eval_record_dict = {
                "evaluation_id": f"eval-{uuid.uuid4().hex[:12]}",
                "model_version": model_version or 0,
                "baseline_model_version": baseline_model_version,
                "evaluation_window_seconds": float(evaluation_window_minutes or 0) * 60.0,
                "sample_count": sample_count,
                "anomaly_rate_candidate": metrics_dict.get("anomaly_rate_candidate", 0.0),
                "anomaly_rate_baseline": metrics_dict.get("anomaly_rate_baseline"),
                "anomaly_disagreement_rate": metrics_dict.get("anomaly_disagreement_rate"),
                "score_distribution_delta": metrics_dict.get("score_distribution_delta"),
                "result": result,
                "evaluated_at": time.time(),
                "details_json": json.dumps(metrics_dict.get("details", {})),
            }

        sql = """
        INSERT INTO model_evaluations (
            evaluation_id, model_version, baseline_model_version, evaluation_window_seconds,
            sample_count, anomaly_rate_candidate, anomaly_rate_baseline, anomaly_disagreement_rate,
            score_distribution_delta, result, evaluated_at, details_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        self.backend.execute(
            sql,
            (
                eval_record_dict["evaluation_id"],
                eval_record_dict["model_version"],
                eval_record_dict.get("baseline_model_version"),
                eval_record_dict.get("evaluation_window_seconds", 0.0),
                eval_record_dict.get("sample_count", 0),
                eval_record_dict.get("anomaly_rate_candidate", 0.0),
                eval_record_dict.get("anomaly_rate_baseline"),
                eval_record_dict.get("anomaly_disagreement_rate"),
                eval_record_dict.get("score_distribution_delta"),
                eval_record_dict["result"],
                eval_record_dict.get("evaluated_at", time.time()),
                eval_record_dict.get("details_json", "{}"),
            ),
        )
        return eval_record_dict["evaluation_id"]

    def list_evaluations(self, model_version: Optional[int] = None, limit: int = 20) -> List[Dict[str, Any]]:
        if model_version is not None:
            rows = self.backend.fetchall(
                "SELECT * FROM model_evaluations WHERE model_version = ? ORDER BY id DESC LIMIT ?",
                (model_version, limit),
            )
        else:
            rows = self.backend.fetchall("SELECT * FROM model_evaluations ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def get_evaluations(self, model_version: Optional[int] = None, limit: int = 20) -> List[Dict[str, Any]]:
        return self.list_evaluations(model_version=model_version, limit=limit)

    def record_audit_log(
        self,
        model_version: int,
        action: str,
        actor: str,
        reason: Optional[str] = None,
        previous_version: Optional[int] = None,
        new_version: Optional[int] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        now = time.time()
        details_json = json.dumps(details) if details else None
        sql = """
        INSERT INTO model_governance_audit (
            model_version, action, actor, timestamp, reason, previous_active_version, new_active_version, details_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """
        self.backend.execute(sql, (model_version, action, actor, now, reason, previous_version, new_version, details_json))

    def list_audit_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        rows = self.backend.fetchall("SELECT * FROM model_governance_audit ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    # -------------------------------------------------------------
    # Artifact Retention Cleanup
    # -------------------------------------------------------------
    def purge_old_models(self, keep_versions: int = 5) -> int:
        """Purge superseded model artifacts while strictly preserving ACTIVE, CANARY, CANDIDATE, and rollback-protected models."""
        active = self.get_active_model()
        active_ver = active.model_version if active else 0

        # Query all model versions ordered descending
        all_models = self.list_models(limit=500)
        if len(all_models) <= keep_versions:
            return 0

        purged_count = 0
        # Keep top N versions and any model with ACTIVE, CANDIDATE, or CANARY state
        for idx, record in enumerate(all_models):
            if idx < keep_versions:
                continue
            ver = record.model_version
            if ver == active_ver or record.status in (ModelState.ACTIVE.value, ModelState.CANDIDATE.value, ModelState.CANARY.value):
                continue

            # Delete artifact payload and set status to PURGED
            self.artifact_store.delete_artifact(ver)
            self.backend.execute(
                "UPDATE model_versions SET status = ?, updated_at = ? WHERE model_version = ?",
                ("PURGED", time.time(), ver),
            )
            self.record_audit_log(ver, action="PURGE", actor="retention_worker", reason=f"Purged superseded model v{ver}")
            purged_count += 1

        if purged_count > 0:
            logger.info(f"Purged {purged_count} old superseded model artifacts (keep_versions={keep_versions}).")
        return purged_count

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
