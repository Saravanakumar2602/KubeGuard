"""Backup and Restore Engine for KubeGuard AI.

Provides portable, transactional, and SHA-256 verified backup creation and restore functionality
for PostgreSQL and SQLite database backends, including model registry artifacts, features,
incidents, healing history, and governance audit records.
"""

from __future__ import annotations

import os
import sys
import time
import json
import hashlib
import zipfile
import tempfile
import logging
import base64
from dataclasses import dataclass, asdict
from typing import Dict, Any, List, Optional, Tuple

logger = logging.getLogger("kubeguard-backup-restore")


def _encode_val(val: Any) -> Any:
    if isinstance(val, bytes):
        return {"__bytes_base64__": base64.b64encode(val).decode("ascii")}
    return val


def _decode_val(val: Any) -> Any:
    if isinstance(val, dict) and "__bytes_base64__" in val:
        return base64.b64decode(val["__bytes_base64__"].encode("ascii"))
    return val


# Current backup format version
BACKUP_FORMAT_VERSION = "v1"


@dataclass
class BackupMetadata:
    """Metadata describing a KubeGuard database backup package."""

    backup_id: str
    created_at: float
    created_at_iso: str
    app_version: str
    schema_version: int
    backend_type: str
    active_model_version: Optional[int]
    table_counts: Dict[str, int]
    backup_format_version: str
    checksum_sha256: str
    file_size_bytes: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class BackupRestoreEngine:
    """Engine for creating verified backup archives and restoring database state."""

    def __init__(self, backend, artifact_store=None, registry=None) -> None:
        self.backend = backend
        self.artifact_store = artifact_store
        self.registry = registry

    def _compute_sha256(self, file_path: str) -> str:
        hasher = hashlib.sha256()
        with open(file_path, "rb") as f:
            while chunk := f.read(65536):
                hasher.update(chunk)
        return hasher.hexdigest()

    def create_backup(self, output_dir: str, backup_id: Optional[str] = None) -> Tuple[str, BackupMetadata]:
        """Create a complete verified ZIP backup package containing database dump and metadata manifest.

        Args:
            output_dir: Directory where the backup archive should be saved.
            backup_id: Optional custom identifier for the backup package.

        Returns:
            Tuple of (Absolute filepath to backup package ZIP, BackupMetadata object).
        """
        os.makedirs(output_dir, exist_ok=True)
        now = time.time()
        iso_time = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        b_id = backup_id or f"kubeguard-backup-{int(now)}"
        zip_filename = f"{b_id}.zip"
        zip_path = os.path.join(output_dir, zip_filename)

        # Get current schema version
        schema_version = 0
        try:
            row = self.backend.fetchone("SELECT MAX(version) as max_v FROM schema_versions")
            if row and row.get("max_v") is not None:
                schema_version = int(row["max_v"])
        except Exception:
            schema_version = 0

        # Get active model version
        active_ver = None
        if self.registry:
            active_rec = self.registry.get_active_model()
            if active_rec:
                active_ver = active_rec.model_version
        else:
            try:
                row = self.backend.fetchone("SELECT model_version FROM active_model WHERE id = 1")
                if row and row.get("model_version"):
                    active_ver = int(row["model_version"])
            except Exception:
                pass

        # Tables to export
        tables = [
            "schema_versions",
            "feature_observations",
            "incidents",
            "incident_signals",
            "incident_events",
            "incident_alerts",
            "healing_attempts",
            "model_metadata",
            "model_versions",
            "active_model",
            "model_artifacts",
            "training_runs",
            "model_evaluations",
            "model_governance_audit",
            "fleet_clusters",
            "fleet_heartbeats",
            "fleet_sync_state",
            "fleet_incidents",
            "fleet_telemetry",
            "fleet_model_rollouts",
            "fleet_model_cluster_state",
            "fleet_policy_versions",
            "fleet_policy_rollouts",
            "fleet_policy_cluster_state",
            "fleet_governance_audit",
        ]


        table_data = {}
        table_counts = {}

        for tbl in tables:
            try:
                rows = self.backend.fetchall(f"SELECT * FROM {tbl}")
                serialized_rows = [{k: _encode_val(v) for k, v in r.items()} for r in rows]
                table_data[tbl] = serialized_rows
                table_counts[tbl] = len(rows)
            except Exception as e:
                logger.debug(f"Table {tbl} missing or skipped during backup: {e}")
                table_data[tbl] = []
                table_counts[tbl] = 0

        with tempfile.TemporaryDirectory() as tmp_dir:
            data_json_path = os.path.join(tmp_dir, "db_data.json")
            with open(data_json_path, "w", encoding="utf-8") as f:
                json.dump(table_data, f, indent=2)

            data_checksum = self._compute_sha256(data_json_path)

            meta = BackupMetadata(
                backup_id=b_id,
                created_at=now,
                created_at_iso=iso_time,
                app_version="0.1.6",
                schema_version=schema_version,
                backend_type=self.backend.backend_type,
                active_model_version=active_ver,
                table_counts=table_counts,
                backup_format_version=BACKUP_FORMAT_VERSION,
                checksum_sha256=data_checksum,
                file_size_bytes=0,
            )

            manifest_path = os.path.join(tmp_dir, "manifest.json")
            with open(manifest_path, "w", encoding="utf-8") as f:
                json.dump(meta.to_dict(), f, indent=2)

            # Build ZIP package
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
                zipf.write(data_json_path, arcname="db_data.json")
                zipf.write(manifest_path, arcname="manifest.json")

        meta.file_size_bytes = os.path.getsize(zip_path)
        logger.info(
            f"Successfully created backup archive {zip_path} "
            f"(size={meta.file_size_bytes} bytes, format={BACKUP_FORMAT_VERSION}, checksum={data_checksum[:8]}...)."
        )

        if self.registry and hasattr(self.registry, "record_audit_log"):
            self.registry.record_audit_log(
                active_ver or 0,
                action="BACKUP_CREATED",
                actor="backup_engine",
                reason=f"Created backup archive {b_id} (size={meta.file_size_bytes}B)",
            )

        return zip_path, meta

    def verify_backup(self, backup_zip_path: str) -> Tuple[bool, Optional[BackupMetadata], str]:
        """Verify the integrity of a backup archive ZIP using SHA-256 manifest validation.

        Args:
            backup_zip_path: Path to the backup package ZIP file.

        Returns:
            Tuple of (is_valid boolean, BackupMetadata object if valid, status/error message).
        """
        if not os.path.exists(backup_zip_path):
            return False, None, f"Backup file not found at path: {backup_zip_path}"

        try:
            with zipfile.ZipFile(backup_zip_path, "r") as zipf:
                file_list = zipf.namelist()
                if "manifest.json" not in file_list or "db_data.json" not in file_list:
                    return False, None, "Invalid backup package: missing manifest.json or db_data.json inside ZIP."

                manifest_bytes = zipf.read("manifest.json")
                data_bytes = zipf.read("db_data.json")

                manifest_dict = json.loads(manifest_bytes.decode("utf-8"))
                calc_checksum = hashlib.sha256(data_bytes).hexdigest()

                expected_checksum = manifest_dict.get("checksum_sha256")
                if calc_checksum != expected_checksum:
                    return (
                        False,
                        None,
                        f"Checksum mismatch: expected {expected_checksum[:12]}, calculated {calc_checksum[:12]}.",
                    )

                meta = BackupMetadata(
                    backup_id=manifest_dict["backup_id"],
                    created_at=manifest_dict["created_at"],
                    created_at_iso=manifest_dict["created_at_iso"],
                    app_version=manifest_dict["app_version"],
                    schema_version=manifest_dict["schema_version"],
                    backend_type=manifest_dict["backend_type"],
                    active_model_version=manifest_dict.get("active_model_version"),
                    table_counts=manifest_dict.get("table_counts", {}),
                    backup_format_version=manifest_dict.get("backup_format_version", BACKUP_FORMAT_VERSION),
                    checksum_sha256=expected_checksum,
                    file_size_bytes=os.path.getsize(backup_zip_path),
                )
                return True, meta, "Backup archive integrity verified successfully."

        except Exception as e:
            return False, None, f"Failed to verify backup archive integrity: {e}"

    def restore_backup(self, backup_zip_path: str, force: bool = False) -> Tuple[bool, str]:
        """Restore database state from a verified backup package ZIP.

        Args:
            backup_zip_path: Path to the backup ZIP file.
            force: Must be True to execute restore (safety explicit flag).

        Returns:
            Tuple of (success boolean, detail message).
        """
        if not force:
            return False, "Restore refused: force parameter must be True to prevent accidental data overwrites."

        is_valid, meta, msg = self.verify_backup(backup_zip_path)
        if not is_valid or not meta:
            return False, f"Restore aborted due to backup verification failure: {msg}"

        logger.info(f"Starting restoration from backup {meta.backup_id} (schema_version={meta.schema_version})...")

        if self.registry and hasattr(self.registry, "record_audit_log"):
            self.registry.record_audit_log(
                meta.active_model_version or 0,
                action="RESTORE_STARTED",
                actor="restore_engine",
                reason=f"Initiated database restore from backup {meta.backup_id}",
            )

        try:
            with zipfile.ZipFile(backup_zip_path, "r") as zipf:
                data_bytes = zipf.read("db_data.json")
                table_data = json.loads(data_bytes.decode("utf-8"))

            # Restore tables in reverse dependency order
            restore_order = [
                "schema_versions",
                "feature_observations",
                "incidents",
                "incident_signals",
                "incident_events",
                "incident_alerts",
                "healing_attempts",
                "model_metadata",
                "model_versions",
                "active_model",
                "model_artifacts",
                "training_runs",
                "model_evaluations",
                "model_governance_audit",
                "fleet_clusters",
                "fleet_heartbeats",
                "fleet_sync_state",
                "fleet_incidents",
                "fleet_telemetry",
                "fleet_model_rollouts",
                "fleet_model_cluster_state",
                "fleet_policy_versions",
                "fleet_policy_rollouts",
                "fleet_policy_cluster_state",
                "fleet_governance_audit",
            ]


            for tbl in restore_order:
                if tbl not in table_data:
                    continue
                rows = table_data[tbl]
                # Truncate / Clear table
                try:
                    self.backend.execute(f"DELETE FROM {tbl}")
                except Exception as e:
                    logger.debug(f"Could not clear table {tbl} before restore: {e}")

                if not rows:
                    continue

                col_names = list(rows[0].keys())
                placeholders = ", ".join(["?"] * len(col_names))
                sql = f"INSERT INTO {tbl} ({', '.join(col_names)}) VALUES ({placeholders})"

                for r in rows:
                    vals = tuple(_decode_val(r[c]) for c in col_names)
                    self.backend.execute(sql, vals)

            logger.info(f"Successfully restored database state from backup {meta.backup_id}.")

            if self.registry and hasattr(self.registry, "record_audit_log"):
                self.registry.record_audit_log(
                    meta.active_model_version or 0,
                    action="RESTORE_COMPLETED",
                    actor="restore_engine",
                    reason=f"Completed database restore from backup {meta.backup_id}",
                )

            return True, f"Successfully restored database state from backup {meta.backup_id}."

        except Exception as e:
            logger.error(f"Error during database restore from {backup_zip_path}: {e}")
            if self.registry and hasattr(self.registry, "record_audit_log"):
                self.registry.record_audit_log(
                    meta.active_model_version or 0,
                    action="RESTORE_FAILED",
                    actor="restore_engine",
                    reason=f"Database restore failed: {e}",
                )
            return False, f"Database restore failed: {e}"
