"""Database schema migration manager for SQLite and PostgreSQL backends."""

from __future__ import annotations

import logging
from typing import List, Tuple
from storage.database import DatabaseBackend

logger = logging.getLogger("kubeguard-storage-migrations")


class MigrationManager:
    """Manages versioned database migrations for KubeGuard persistence layers."""

    def __init__(self, backend: DatabaseBackend) -> None:
        self.backend = backend

    def initialize_schema(self) -> None:
        """Apply all missing schema migrations in sequence."""
        self._ensure_version_table()
        current_version = self.get_current_version()
        logger.info(f"Current database schema version: {current_version} (Backend: {self.backend.backend_type})")

        migrations = self._get_migrations()
        for version, description, sql_statements in migrations:
            if version > current_version:
                logger.info(f"Applying migration v{version}: {description}")
                for sql in sql_statements:
                    self.backend.execute(sql)
                self._record_version(version, description)
                logger.info(f"Successfully applied migration v{version}")

    def _ensure_version_table(self) -> None:
        if self.backend.backend_type == "sqlite":
            sql = """
            CREATE TABLE IF NOT EXISTS schema_versions (
                version INTEGER PRIMARY KEY,
                description TEXT NOT NULL,
                applied_at REAL NOT NULL
            );
            """
        else:
            sql = """
            CREATE TABLE IF NOT EXISTS schema_versions (
                version INTEGER PRIMARY KEY,
                description VARCHAR(255) NOT NULL,
                applied_at DOUBLE PRECISION NOT NULL
            );
            """
        self.backend.execute(sql)

    def get_current_version(self) -> int:
        res = self.backend.fetchone("SELECT MAX(version) as max_ver FROM schema_versions")
        if res and res.get("max_ver") is not None:
            return int(res["max_ver"])
        return 0

    def _record_version(self, version: int, description: str) -> None:
        import time
        self.backend.execute(
            "INSERT INTO schema_versions (version, description, applied_at) VALUES (?, ?, ?)",
            (version, description, time.time()),
        )

    def _get_migrations(self) -> List[Tuple[int, str, List[str]]]:
        is_sqlite = self.backend.backend_type == "sqlite"
        pk_auto = "INTEGER PRIMARY KEY AUTOINCREMENT" if is_sqlite else "SERIAL PRIMARY KEY"
        real_type = "REAL" if is_sqlite else "DOUBLE PRECISION"

        v1_statements = [
            f"""
            CREATE TABLE IF NOT EXISTS feature_observations (
                id {pk_auto},
                timestamp {real_type} NOT NULL,
                namespace VARCHAR(255) NOT NULL,
                pod VARCHAR(255) NOT NULL,
                cpu_current {real_type},
                cpu_average {real_type},
                cpu_max {real_type},
                cpu_min {real_type},
                cpu_trend {real_type},
                memory_current {real_type},
                memory_average {real_type},
                memory_max {real_type},
                memory_min {real_type},
                memory_trend {real_type},
                restart_count INTEGER
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_ns_pod_ts ON feature_observations (namespace, pod, timestamp);",
            "CREATE INDEX IF NOT EXISTS idx_ts ON feature_observations (timestamp);",

            f"""
            CREATE TABLE IF NOT EXISTS incidents (
                id {pk_auto},
                incident_id VARCHAR(255) UNIQUE NOT NULL,
                namespace VARCHAR(255) NOT NULL,
                pod VARCHAR(255) NOT NULL,
                created_at {real_type} NOT NULL,
                updated_at {real_type} NOT NULL,
                status VARCHAR(50) NOT NULL,
                risk_level VARCHAR(50) NOT NULL,
                risk_score INTEGER NOT NULL,
                recommendation TEXT NOT NULL
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_inc_id ON incidents (incident_id);",
            "CREATE INDEX IF NOT EXISTS idx_inc_ns_pod_status ON incidents (namespace, pod, status);",
            "CREATE INDEX IF NOT EXISTS idx_inc_status ON incidents (status);",

            f"""
            CREATE TABLE IF NOT EXISTS incident_signals (
                id {pk_auto},
                incident_id VARCHAR(255) NOT NULL,
                signal_name VARCHAR(255) NOT NULL,
                severity VARCHAR(50) NOT NULL,
                value TEXT,
                description TEXT,
                detected_at VARCHAR(100) NOT NULL
            );
            """,

            f"""
            CREATE TABLE IF NOT EXISTS incident_events (
                id {pk_auto},
                incident_id VARCHAR(255) NOT NULL,
                timestamp VARCHAR(100) NOT NULL,
                event_type VARCHAR(100) NOT NULL,
                description TEXT NOT NULL,
                severity VARCHAR(50) NOT NULL
            );
            """,

            f"""
            CREATE TABLE IF NOT EXISTS incident_alerts (
                id {pk_auto},
                incident_id VARCHAR(255) NOT NULL,
                alert_name VARCHAR(255) NOT NULL,
                severity VARCHAR(50) NOT NULL,
                fired_at VARCHAR(100) NOT NULL,
                resolved_at VARCHAR(100)
            );
            """,

            f"""
            CREATE TABLE IF NOT EXISTS healing_attempts (
                id {pk_auto},
                attempt_id VARCHAR(255) UNIQUE NOT NULL,
                incident_id VARCHAR(255) NOT NULL,
                namespace VARCHAR(255) NOT NULL,
                pod VARCHAR(255) NOT NULL,
                action VARCHAR(100) NOT NULL,
                reason TEXT NOT NULL,
                requested_at {real_type} NOT NULL,
                completed_at {real_type},
                status VARCHAR(50) NOT NULL,
                dry_run INTEGER NOT NULL,
                verification_result TEXT,
                error_message TEXT
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_healing_inc ON healing_attempts (incident_id);",

            """
            CREATE TABLE IF NOT EXISTS healing_locks (
                lock_key VARCHAR(255) PRIMARY KEY,
                owner_id VARCHAR(255) NOT NULL,
                acquired_at DOUBLE PRECISION NOT NULL,
                expires_at DOUBLE PRECISION NOT NULL
            );
            """,

            f"""
            CREATE TABLE IF NOT EXISTS model_metadata (
                id {pk_auto},
                model_version INTEGER UNIQUE NOT NULL,
                trained_at VARCHAR(100) NOT NULL,
                trained_at_timestamp {real_type} NOT NULL,
                training_sample_count INTEGER NOT NULL,
                model_source VARCHAR(100) NOT NULL,
                contamination {real_type},
                random_state INTEGER,
                feature_names TEXT
            );
            """
        ]
        blob_type = "BLOB" if is_sqlite else "BYTEA"

        v2_statements = [
            f"""
            CREATE TABLE IF NOT EXISTS model_versions (
                id {pk_auto},
                model_version INTEGER UNIQUE NOT NULL,
                status VARCHAR(50) NOT NULL,
                feature_schema_version VARCHAR(50) NOT NULL,
                algorithm VARCHAR(100) NOT NULL,
                trained_at VARCHAR(100) NOT NULL,
                trained_at_timestamp {real_type} NOT NULL,
                training_sample_count INTEGER NOT NULL,
                model_source VARCHAR(100) NOT NULL,
                contamination {real_type},
                random_state INTEGER,
                feature_names TEXT,
                artifact_checksum VARCHAR(128),
                artifact_size INTEGER,
                artifact_path TEXT,
                created_at {real_type} NOT NULL,
                updated_at {real_type} NOT NULL
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_mv_status ON model_versions (status);",
            "CREATE INDEX IF NOT EXISTS idx_mv_ver ON model_versions (model_version);",

            f"""
            CREATE TABLE IF NOT EXISTS active_model (
                id INTEGER PRIMARY KEY,
                model_version INTEGER NOT NULL,
                promoted_at {real_type} NOT NULL,
                promoted_by VARCHAR(255) NOT NULL
            );
            """,

            f"""
            CREATE TABLE IF NOT EXISTS model_artifacts (
                model_version INTEGER PRIMARY KEY,
                checksum VARCHAR(128) NOT NULL,
                artifact_data {blob_type},
                created_at {real_type} NOT NULL
            );
            """
        ]

        v3_statements = [
            f"""
            CREATE TABLE IF NOT EXISTS training_runs (
                id {pk_auto},
                run_id VARCHAR(255) UNIQUE NOT NULL,
                status VARCHAR(50) NOT NULL,
                started_at {real_type} NOT NULL,
                completed_at {real_type},
                triggered_by VARCHAR(100) NOT NULL,
                training_window_start {real_type},
                training_window_end {real_type},
                sample_count INTEGER NOT NULL,
                feature_schema_version VARCHAR(50) NOT NULL,
                model_version INTEGER,
                failure_reason TEXT,
                created_at {real_type} NOT NULL
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_tr_run_id ON training_runs (run_id);",
            "CREATE INDEX IF NOT EXISTS idx_tr_status ON training_runs (status);",

            f"""
            CREATE TABLE IF NOT EXISTS model_evaluations (
                id {pk_auto},
                evaluation_id VARCHAR(255) UNIQUE NOT NULL,
                model_version INTEGER NOT NULL,
                baseline_model_version INTEGER,
                evaluation_window_seconds {real_type} NOT NULL,
                sample_count INTEGER NOT NULL,
                anomaly_rate_candidate {real_type} NOT NULL,
                anomaly_rate_baseline {real_type},
                anomaly_disagreement_rate {real_type},
                score_distribution_delta {real_type},
                result VARCHAR(50) NOT NULL,
                evaluated_at {real_type} NOT NULL,
                details_json TEXT
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_me_ver ON model_evaluations (model_version);",
            "CREATE INDEX IF NOT EXISTS idx_me_res ON model_evaluations (result);",

            f"""
            CREATE TABLE IF NOT EXISTS model_governance_audit (
                id {pk_auto},
                model_version INTEGER NOT NULL,
                action VARCHAR(50) NOT NULL,
                actor VARCHAR(100) NOT NULL,
                timestamp {real_type} NOT NULL,
                reason TEXT,
                previous_active_version INTEGER,
                new_active_version INTEGER,
                details_json TEXT
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_mga_ver ON model_governance_audit (model_version);",
            "CREATE INDEX IF NOT EXISTS idx_mga_action ON model_governance_audit (action);"
        ]

        v4_statements = [

            f"""
            CREATE TABLE IF NOT EXISTS fleet_clusters (
                cluster_id VARCHAR(255) PRIMARY KEY,
                cluster_name VARCHAR(255) NOT NULL,
                region VARCHAR(100) NOT NULL,
                environment VARCHAR(100) NOT NULL,
                kubernetes_version VARCHAR(100),
                kubeguard_version VARCHAR(100),
                status VARCHAR(50) NOT NULL,
                last_seen {real_type} NOT NULL,
                registered_at {real_type} NOT NULL,
                agent_version VARCHAR(100),
                capabilities_json TEXT,
                auth_token_hash VARCHAR(255)
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_fc_status ON fleet_clusters (status);",
            "CREATE INDEX IF NOT EXISTS idx_fc_region ON fleet_clusters (region);",

            f"""
            CREATE TABLE IF NOT EXISTS fleet_heartbeats (
                id {pk_auto},
                cluster_id VARCHAR(255) NOT NULL,
                timestamp {real_type} NOT NULL,
                agent_version VARCHAR(100),
                kubernetes_version VARCHAR(100),
                health_status VARCHAR(50) NOT NULL,
                sync_sequence INTEGER,
                details_json TEXT
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_fh_cid ON fleet_heartbeats (cluster_id);",
            "CREATE INDEX IF NOT EXISTS idx_fh_ts ON fleet_heartbeats (timestamp);",

            f"""
            CREATE TABLE IF NOT EXISTS fleet_sync_state (
                cluster_id VARCHAR(255) PRIMARY KEY,
                last_received_sequence INTEGER NOT NULL DEFAULT 0,
                last_acknowledged_sequence INTEGER NOT NULL DEFAULT 0,
                updated_at {real_type} NOT NULL
            );
            """,

            f"""
            CREATE TABLE IF NOT EXISTS fleet_incidents (
                id {pk_auto},
                cluster_id VARCHAR(255) NOT NULL,
                local_incident_id VARCHAR(255) NOT NULL,
                namespace VARCHAR(255) NOT NULL,
                workload VARCHAR(255) NOT NULL,
                risk_level VARCHAR(50) NOT NULL,
                risk_score INTEGER NOT NULL,
                first_seen {real_type} NOT NULL,
                last_seen {real_type} NOT NULL,
                status VARCHAR(50) NOT NULL,
                details_json TEXT,
                UNIQUE(cluster_id, local_incident_id)
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_fi_cid ON fleet_incidents (cluster_id);",
            "CREATE INDEX IF NOT EXISTS idx_fi_status ON fleet_incidents (status);",
            "CREATE INDEX IF NOT EXISTS idx_fi_risk ON fleet_incidents (risk_level);",

            f"""
            CREATE TABLE IF NOT EXISTS fleet_telemetry (
                id {pk_auto},
                cluster_id VARCHAR(255) NOT NULL,
                timestamp {real_type} NOT NULL,
                cpu_health {real_type},
                memory_health {real_type},
                restart_count INTEGER,
                anomaly_count INTEGER,
                incident_count INTEGER,
                risk_distribution_json TEXT,
                details_json TEXT
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_ft_cid ON fleet_telemetry (cluster_id);",
            "CREATE INDEX IF NOT EXISTS idx_ft_ts ON fleet_telemetry (timestamp);"
        ]

        v5_statements = [

            f"""
            CREATE TABLE IF NOT EXISTS fleet_model_rollouts (
                rollout_id VARCHAR(255) PRIMARY KEY,
                model_version INTEGER NOT NULL,
                strategy VARCHAR(50) NOT NULL,
                status VARCHAR(50) NOT NULL,
                target_clusters_json TEXT,
                rollout_percentage INTEGER DEFAULT 100,
                stage INTEGER DEFAULT 1,
                approval_status VARCHAR(50) NOT NULL,
                created_by VARCHAR(100) NOT NULL,
                created_at {real_type} NOT NULL,
                updated_at {real_type} NOT NULL,
                details_json TEXT
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_fmr_status ON fleet_model_rollouts (status);",
            "CREATE INDEX IF NOT EXISTS idx_fmr_mv ON fleet_model_rollouts (model_version);",

            f"""
            CREATE TABLE IF NOT EXISTS fleet_model_cluster_state (
                id {pk_auto},
                rollout_id VARCHAR(255) NOT NULL,
                cluster_id VARCHAR(255) NOT NULL,
                desired_model_version INTEGER NOT NULL,
                actual_model_version INTEGER,
                status VARCHAR(50) NOT NULL,
                validation_reason TEXT,
                updated_at {real_type} NOT NULL,
                details_json TEXT,
                UNIQUE(rollout_id, cluster_id)
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_fmcs_cid ON fleet_model_cluster_state (cluster_id);",
            "CREATE INDEX IF NOT EXISTS idx_fmcs_status ON fleet_model_cluster_state (status);",

            f"""
            CREATE TABLE IF NOT EXISTS fleet_policy_versions (
                policy_id VARCHAR(255) NOT NULL,
                version INTEGER NOT NULL,
                checksum VARCHAR(128) NOT NULL,
                schema_version INTEGER NOT NULL DEFAULT 1,
                policy_json TEXT NOT NULL,
                status VARCHAR(50) NOT NULL,
                created_by VARCHAR(100) NOT NULL,
                created_at {real_type} NOT NULL,
                updated_at {real_type} NOT NULL,
                PRIMARY KEY (policy_id, version)
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_fpv_status ON fleet_policy_versions (status);",

            f"""
            CREATE TABLE IF NOT EXISTS fleet_policy_rollouts (
                rollout_id VARCHAR(255) PRIMARY KEY,
                policy_id VARCHAR(255) NOT NULL,
                version INTEGER NOT NULL,
                strategy VARCHAR(50) NOT NULL,
                status VARCHAR(50) NOT NULL,
                target_clusters_json TEXT,
                approval_status VARCHAR(50) NOT NULL,
                created_by VARCHAR(100) NOT NULL,
                created_at {real_type} NOT NULL,
                updated_at {real_type} NOT NULL,
                details_json TEXT
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_fpr_status ON fleet_policy_rollouts (status);",

            f"""
            CREATE TABLE IF NOT EXISTS fleet_policy_cluster_state (
                id {pk_auto},
                rollout_id VARCHAR(255) NOT NULL,
                cluster_id VARCHAR(255) NOT NULL,
                policy_id VARCHAR(255) NOT NULL,
                desired_version INTEGER NOT NULL,
                actual_version INTEGER,
                status VARCHAR(50) NOT NULL,
                validation_reason TEXT,
                updated_at {real_type} NOT NULL,
                details_json TEXT,
                UNIQUE(rollout_id, cluster_id)
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_fpcs_cid ON fleet_policy_cluster_state (cluster_id);",
            "CREATE INDEX IF NOT EXISTS idx_fpcs_status ON fleet_policy_cluster_state (status);",

            f"""
            CREATE TABLE IF NOT EXISTS fleet_governance_audit (
                id {pk_auto},
                entity_type VARCHAR(50) NOT NULL,
                entity_id VARCHAR(255) NOT NULL,
                version INTEGER NOT NULL,
                action VARCHAR(50) NOT NULL,
                actor VARCHAR(100) NOT NULL,
                target_cluster VARCHAR(255),
                result VARCHAR(50) NOT NULL,
                reason TEXT,
                timestamp {real_type} NOT NULL,
                details_json TEXT
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_fga_entity ON fleet_governance_audit (entity_type, entity_id);",
            "CREATE INDEX IF NOT EXISTS idx_fga_action ON fleet_governance_audit (action);",
            "CREATE INDEX IF NOT EXISTS idx_fga_ts ON fleet_governance_audit (timestamp);"
        ]

        v6_statements = [
            f"""
            CREATE TABLE IF NOT EXISTS ops_digests (
                id {pk_auto},
                digest_id VARCHAR(255) UNIQUE NOT NULL,
                created_at {real_type} NOT NULL,
                window_hours {real_type} NOT NULL,
                state_fingerprint VARCHAR(128) NOT NULL,
                summary_text TEXT NOT NULL,
                model_used VARCHAR(100) NOT NULL,
                source VARCHAR(50) NOT NULL,
                prompt_tokens INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                payload_json TEXT
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_ops_digests_created ON ops_digests (created_at);",
            "CREATE INDEX IF NOT EXISTS idx_ops_digests_fp ON ops_digests (state_fingerprint);",
        ]

        return [
            (1, "Initial KubeGuard HA Schema V1", v1_statements),
            (2, "Centralized Model Registry & Artifact Store V2", v2_statements),
            (3, "Production ML Governance, Training Runs & Evaluation V3", v3_statements),
            (4, "Multi-Cluster Fleet Observability Schema V4", v4_statements),
            (5, "Global ML Distribution & Policy Governance Schema V5", v5_statements),
            (6, "Shift Ops Digest & AI Summary Persistence V6", v6_statements),
        ]

