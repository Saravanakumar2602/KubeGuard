# KubeGuard AI — Developer Architecture, Schema & Configuration Reference

This developer reference consolidates the internal module architecture, ML feature/scoring pipeline, versioned database schemas (`V1`–`V5`), startup configuration validation rules, Prometheus telemetry catalog, and `kubeguard` CLI command surface directly from the codebase.

---

## Table of Contents

1. [Repository & Service Architecture Map](#1-repository--service-architecture-map)
2. [Metrics Collection & 11-Feature ML Pipeline](#2-metrics-collection--11-feature-ml-pipeline)
3. [Deterministic Rule Engine & Risk Scoring](#3-deterministic-rule-engine--risk-scoring)
4. [Database Schema & Migrations (`V1`–`V5`)](#4-database-schema--migrations-v1v5)
5. [Configuration & Startup Validation (`KubeGuardConfig`)](#5-configuration--startup-validation-kubeguardconfig)
6. [Prometheus Self-Observability Metrics Catalog](#6-prometheus-self-observability-metrics-catalog)
7. [KubeGuard CLI Command Reference](#7-kubeguard-cli-command-reference)

---

## 1. Repository & Service Architecture Map

| Directory | Responsibility | Key Entry Points / Modules |
| :--- | :--- | :--- |
| [`collector-service/src/`](../../collector-service/src/) | Prometheus HTTP client & instant pod discovery/scraping | `kubeguard_prometheus_client.py`, `collector.py` (`Collector`, `PodMetrics`) |
| [`feature-service/src/`](../../feature-service/src/) | Range queries and statistical/trend feature extraction | `feature_service.py` (`FeatureService`, `PodFeatures`, `PodMetricHistory`, `MetricSample`) |
| [`prediction-service/src/`](../../prediction-service/src/) | FastAPI server, background `MonitoringWorker`, `IsolationForestDetector`, `RuleEngine`, `IncidentManager`, `ModelEvaluator` | `api.py`, `config.py`, `worker.py`, `anomaly_detector.py`, `rule_engine.py`, `metrics.py` |
| [`prediction-service/src/storage/`](../../prediction-service/src/storage/) | Dual SQLite/PostgreSQL backend, schema migrations (`V1`–`V5`), artifact store, and backup/restore engine | `database.py`, `sqlite_backend.py`, `postgres_backend.py`, `migrations.py`, `artifact_store.py`, `backup_restore.py` |
| [`prediction-service/src/healing/`](../../prediction-service/src/healing/) | Policy-guarded auto-healing, Kubernetes execution, and post-action verification | `engine.py`, `policy.py`, `actions.py`, `executor.py`, `verifier.py` |
| [`prediction-service/src/fleet/`](../../prediction-service/src/fleet/) | Multi-cluster hub/agent protocol, buffered sync, model distribution, declarative policy governance, reconciliation, and audit | `protocol.py`, `cluster_registry.py`, `synchronization.py`, `buffer.py`, `authorization.py`, `model_distribution.py`, `policy_governance.py`, `reconciliation.py`, `audit.py` |
| [`prediction-service/src/chaos/`](../../prediction-service/src/chaos/) | Fault-injection safety guardrails and audit trail | `safety_guard.py`, `audit.py` |
| [`cli/kubeguard_cli/`](../../cli/kubeguard_cli/) | Typer/Rich operator CLI (`kubeguard-cli` v0.2.1) | `main.py`, `commands/*`, `storage/*`, `utils/*` |
| [`helm/kubeguard/`](../../helm/kubeguard/) | Kubernetes Helm chart (`version: 0.1.7`, `appVersion: v1.1.0-phase35`) | `Chart.yaml`, `values.yaml`, `values-development.yaml`, `values-production.yaml`, `values-fleet.yaml` |

---

## 2. Metrics Collection & 11-Feature ML Pipeline

### Prometheus Queries ([`collector.py`](../../collector-service/src/collector.py) & [`feature_service.py`](../../feature-service/src/feature_service.py))

1. **Pod Discovery**:
   ```promql
   kube_pod_info{namespace="<namespace>"}
   ```
2. **CPU Usage Rate (5m window)**:
   ```promql
   sum by (pod, namespace) (
     rate(container_cpu_usage_seconds_total{
       namespace="<namespace>",
       container!="",
       container!="POD"
     }[5m])
   )
   ```
3. **Memory Working Set Bytes**:
   ```promql
   sum by (pod, namespace) (
     container_memory_working_set_bytes{
       namespace="<namespace>",
       container!="",
       container!="POD"
     }
   )
   ```
4. **Container Restarts**:
   ```promql
   sum by (pod, namespace) (
     kube_pod_container_status_restarts_total{namespace="<namespace>"}
   )
   ```

### 11-Feature Input Vector (`IsolationForestDetector`)

Defined in [`anomaly_detector.py`](../../prediction-service/src/anomaly_detector.py) (`_extract_feature_vector`), every observation must populate all 11 numerical features in exact order (any `None` raises a `ValueError` to reject incomplete samples):

| Index | Field Name | Unit / Meaning |
| :--- | :--- | :--- |
| `0` | `cpu_current` | Current CPU cores/sec |
| `1` | `cpu_average` | Window mean CPU usage |
| `2` | `cpu_max` | Window peak CPU usage |
| `3` | `cpu_min` | Window minimum CPU usage |
| `4` | `cpu_trend` | Linear trend slope (CPU cores/sec) |
| `5` | `memory_current` | Current working set bytes |
| `6` | `memory_average` | Window mean memory bytes |
| `7` | `memory_max` | Window peak memory bytes |
| `8` | `memory_min` | Window minimum memory bytes |
| `9` | `memory_trend` | Linear trend slope (bytes/sec) |
| `10` | `restart_count` | Total container restarts (cast to `float`) |

### Model Initialization & Shadow Canary Isolation
- **Startup Order** (`PredictionOrchestrator.initialize_model` in `api.py`):
  1. Synchronize active model from `ModelRegistry` (`sync_active_model`).
  2. Load persisted `.joblib` artifact from disk (`MODEL_PATH`) if present.
  3. Train historical model if stored observations `>= min_training_samples` (default `50`).
  4. Fall back to bootstrap baseline model.
- **Shadow Canary Isolation** (`canary_evaluate_sample`): Runs predictions on `CANDIDATE` or `CANARY` models solely for debug logging/telemetry; candidate predictions **never** influence `RiskResult`, incident creation, or healing decisions.

---

## 3. Deterministic Rule Engine & Risk Scoring

Implemented in [`prediction-service/src/rule_engine.py`](../../prediction-service/src/rule_engine.py) (`RuleEngine`):

| Parameter | Default Value | Purpose |
| :--- | :--- | :--- |
| `cpu_trend_threshold` | `0.0001` cores/s | Triggers CPU upward trend rule |
| `cpu_high_threshold` | `0.8` cores (800m) | Sustained high CPU threshold |
| `cpu_critical_threshold` | `1.5` cores (1500m) | Critical CPU threshold |
| `memory_trend_threshold` | `1000.0` bytes/s | Active or historical memory leak slope threshold |
| `restart_warning_threshold` | `1` | Warning restart count threshold |
| `restart_critical_threshold` | `4` | Critical restart count threshold |
| `historical_memory_trend_lookback_seconds` | `3600.0` (1 hour) | Lookback window for recent memory growth |
| `ml_anomaly_weight` | `40` | Points added when `anomaly.is_anomaly` is `True` |
| `memory_trend_weight` | `25` | Points added for active memory growth (`historical_memory_trend_weight` default `15` if recent historical growth occurred) |
| `cpu_trend_weight` | `20` | Points added for CPU trend/utilization signals |
| `restart_weight` | `15` | Points added for restart thresholds |
| `low_medium_boundary` | `30` | Score threshold separating `LOW` and `MEDIUM` |
| `medium_high_boundary` | `60` | Score threshold separating `MEDIUM` and `HIGH` |

---

## 4. Database Schema & Migrations (`V1`–`V5`)

Managed by `MigrationManager` in [`prediction-service/src/storage/migrations.py`](../../prediction-service/src/storage/migrations.py) across both **SQLite** and **PostgreSQL**:

| Migration | Description | Tables Created |
| :--- | :--- | :--- |
| **Meta** | Version tracking | `schema_versions` |
| **V1** | Initial KubeGuard HA Schema | `feature_observations`, `incidents`, `incident_signals`, `incident_events`, `incident_alerts`, `healing_attempts`, `healing_locks`, `model_metadata` |
| **V2** | Centralized Model Registry & Artifact Store | `model_versions`, `active_model`, `model_artifacts` |
| **V3** | Production ML Governance, Training Runs & Evaluation | `training_runs`, `model_evaluations`, `model_governance_audit` |
| **V4** | Multi-Cluster Fleet Observability | `fleet_clusters`, `fleet_heartbeats`, `fleet_sync_state`, `fleet_incidents`, `fleet_telemetry` |
| **V5** | Global ML Distribution & Policy Governance | `fleet_model_rollouts`, `fleet_model_cluster_state`, `fleet_policy_versions`, `fleet_policy_rollouts`, `fleet_policy_cluster_state`, `fleet_governance_audit` |

> **Multi-Cluster Idempotency**: `fleet_incidents` enforces `UNIQUE(cluster_id, local_incident_id)`. `fleet_model_cluster_state` and `fleet_policy_cluster_state` enforce `UNIQUE(rollout_id, cluster_id)`.

---

## 5. Configuration & Startup Validation (`KubeGuardConfig`)

Implemented in [`prediction-service/src/config.py`](../../prediction-service/src/config.py) (`KubeGuardConfig.from_env()`). Startup **fails fast** with a `ValueError` if any required invariant is violated.

### Core, Monitoring & Database Environment Variables

| Environment Variable | Default | Validation Rule |
| :--- | :--- | :--- |
| `PROMETHEUS_URL` | `http://localhost:9090` | Prometheus base URL |
| `ALERTMANAGER_URL` | `http://kube-prometheus-stack-alertmanager.monitoring.svc:9093` | Alertmanager base URL |
| `MONITOR_NAMESPACES` | `demo,kubeguard-test` | Comma-separated namespaces (falls back to `["demo"]` if empty) |
| `MONITOR_INTERVAL_SECONDS` | `30` | Float `> 0` |
| `FEATURE_STORE_PATH` | `/data/kubeguard.db` | SQLite file path |
| `FEATURE_RETENTION_DAYS` | `7` | Integer `>= 1` |
| `MODEL_PATH` | `/data/kubeguard-isolation-forest.joblib` | Local model artifact path |
| `MIN_TRAINING_SAMPLES` | `50` | Integer `>= 1` |
| `MODEL_RETRAIN_INTERVAL_SECONDS` | `3600` | Float `> 0` |
| `LOG_LEVEL` | `INFO` | One of `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `LOG_FORMAT` | `text` | One of `text`, `json` |
| `WORKER_HEALTH_TIMEOUT_SECONDS` | `90` | Float `> 0` |
| `INCIDENT_RESOLUTION_GRACE_SECONDS` | `120` | Float `>= 0` |
| `INCIDENT_RETENTION_DAYS` | `30` | Integer `>= 1` |
| `DATABASE_BACKEND` | `sqlite` | `sqlite` or `postgresql`; **fails if `sqlite` with `REPLICA_COUNT > 1`** |
| `DATABASE_HOST` / `PORT` / `NAME` / `USER` / `PASSWORD` | `localhost` / `5432` / `kubeguard` / `postgres` / `""` | `DATABASE_HOST` required when `DATABASE_BACKEND=postgresql` |

### Security, Auto-Healing, Webhook, ML & Fleet Variables

| Environment Variable | Default | Validation Rule / Notes |
| :--- | :--- | :--- |
| `API_AUTH_ENABLED` / `API_TOKEN` | `false` / `""` | `API_TOKEN` required if `API_AUTH_ENABLED=true` |
| `HEALING_ENABLED` / `HEALING_DRY_RUN` | `false` / `true` | Dry-run safe by default |
| `HEALING_MIN_INCIDENT_AGE_SECONDS` | `60` | Float `>= 0` |
| `HEALING_COOLDOWN_SECONDS` | `300` | Float `>= 0` |
| `HEALING_MAX_ACTIONS_PER_HOUR` | `3` | Integer `>= 1` |
| `HEALING_EXCLUDED_NAMESPACES` | `kube-system,monitoring,kubeguard` | Comma-separated excluded namespaces |
| `WEBHOOK_ENABLED` / `WEBHOOK_URL` | `false` / `""` | `WEBHOOK_URL` required and must start with `http://` or `https://` when enabled |
| `ML_RETRAINING_ENABLED` / `ML_AUTO_PROMOTION` | `false` / `false` | Automated retraining & auto-promotion disabled by default |
| `ML_REQUIRE_EVALUATION` / `ML_REQUIRE_CANARY` | `true` / `true` | Governance safety gates |
| `ML_KEEP_VERSIONS` | `5` | Retention count for superseded models |
| `FLEET_ENABLED` / `FLEET_ROLE` | `false` / `agent` | `FLEET_ROLE` must be `agent` or `hub`; `FLEET_HUB_URL` required if `FLEET_ENABLED=true` and `FLEET_ROLE=agent` |
| `FLEET_MODEL_DISTRIBUTION_ENABLED` / `FLEET_POLICY_GOVERNANCE_ENABLED` | `false` / `false` | Disabled by default |

---

## 6. Prometheus Self-Observability Metrics Catalog

All metrics below are defined in [`prediction-service/src/metrics.py`](../../prediction-service/src/metrics.py) and exported at `GET /metrics`:

### Workload Telemetry
- `kubeguard_pod_risk_score` (`Gauge`, labels: `namespace`, `pod`)
- `kubeguard_pod_anomaly` (`Gauge`, labels: `namespace`, `pod`)
- `kubeguard_pod_risk_level` (`Gauge`, labels: `namespace`, `pod`, `level`)
- `kubeguard_pod_cpu_trend` (`Gauge`, labels: `namespace`, `pod`)
- `kubeguard_pod_memory_trend_bytes_per_second` (`Gauge`, labels: `namespace`, `pod`)
- `kubeguard_pod_restart_count` (`Gauge`, labels: `namespace`, `pod`)

### Worker, Prediction & Feature Store
- `kubeguard_monitoring_cycles_total` (`Counter`), `kubeguard_monitoring_cycle_failures_total` (`Counter`), `kubeguard_monitoring_cycle_duration_seconds` (`Histogram`)
- `kubeguard_worker_last_success_timestamp` (`Gauge`), `kubeguard_worker_last_cycle_timestamp` (`Gauge`), `kubeguard_worker_pods_evaluated` (`Gauge`), `kubeguard_worker_healthy` (`Gauge`)
- `kubeguard_pod_predictions_total` (`Counter`, labels: `namespace`, `result`), `kubeguard_prediction_duration_seconds` (`Histogram`, labels: `namespace`)
- `kubeguard_feature_store_observations_total` (`Counter`), `kubeguard_feature_store_errors_total` (`Counter`), `kubeguard_feature_store_records` (`Gauge`)

### Model Lifecycle, Governance & Incidents
- `kubeguard_model_training_total` (`Counter`), `kubeguard_model_training_duration_seconds` (`Histogram`), `kubeguard_model_load_total` (`Counter`), `kubeguard_model_info` (`Gauge`)
- `kubeguard_model_sync_total` (`Counter`), `kubeguard_model_sync_failures_total` (`Counter`), `kubeguard_model_artifact_verification_failures_total` (`Counter`)
- `kubeguard_model_training_runs_total` (`Counter`), `kubeguard_model_evaluations_total` (`Counter`), `kubeguard_model_canary_evaluations_total` (`Counter`), `kubeguard_model_promotions_total` (`Counter`), `kubeguard_model_retention_purges_total` (`Counter`)
- `kubeguard_incidents_created_total` (`Counter`), `kubeguard_incidents_resolved_total` (`Counter`), `kubeguard_active_incidents` (`Gauge`), `kubeguard_incident_duration_seconds` (`Histogram`)

### Healing, Webhook, DB Locks, Disaster Recovery & Fleet
- `kubeguard_healing_attempts_total`, `kubeguard_healing_failures_total`, `kubeguard_healing_duration_seconds`, `kubeguard_healing_enabled`, `kubeguard_healing_dry_run`
- `kubeguard_webhook_requests_total`, `kubeguard_webhook_duration_seconds`
- `kubeguard_db_lock_acquisition_duration_seconds`, `kubeguard_db_lock_conflicts_total`
- `kubeguard_backup_operations_total`, `kubeguard_restore_operations_total`, `kubeguard_recovery_failures_total`, `kubeguard_lock_recovery_total`, `kubeguard_model_recovery_total`, `kubeguard_database_recovery_total`
- `kubeguard_fleet_clusters_total`, `kubeguard_fleet_events_received_total`, `kubeguard_fleet_events_rejected_total`, `kubeguard_fleet_sync_batches_total`, `kubeguard_fleet_sync_failures_total`, `kubeguard_fleet_buffered_events`, `kubeguard_fleet_heartbeat_age_seconds`
- `kubeguard_fleet_model_distributions_total`, `kubeguard_fleet_model_distribution_failures_total`, `kubeguard_fleet_model_validation_total`, `kubeguard_fleet_model_rollouts_total`, `kubeguard_fleet_model_rollbacks_total`
- `kubeguard_fleet_policy_distributions_total`, `kubeguard_fleet_policy_validation_failures_total`, `kubeguard_fleet_policy_rollouts_total`, `kubeguard_fleet_policy_rollbacks_total`, `kubeguard_fleet_drift_total`

---

## 7. KubeGuard CLI Command Reference

Defined in [`cli/kubeguard_cli/main.py`](../../cli/kubeguard_cli/main.py) (`kubeguard` console script).

### Global Flags
- `--context` (`env: KUBEGUARD_CONTEXT`)
- `--namespace`, `-n` (`env: KUBEGUARD_NAMESPACE`, default `kubeguard`)
- `--token` (`env: KUBEGUARD_API_TOKEN`)

### Registered Commands & Subcommand Groups

| Command / Group | Subcommands | Purpose |
| :--- | :--- | :--- |
| `kubeguard version` | — | Display CLI and target chart/app version info |
| `kubeguard install` | — | Preflight-verified Helm installation |
| `kubeguard uninstall` | — | Remove KubeGuard Helm release |
| `kubeguard status` | — | Deployment and workload status overview |
| `kubeguard health` | — | Query `/health` endpoint |
| `kubeguard diagnostics` | — | Run `/diagnostics` platform checks |
| `kubeguard pods` | — | Inspect pod risk scores and anomaly state |
| `kubeguard alerts` | — | View active Prometheus/Alertmanager alerts |
| `kubeguard incidents` | — | List and inspect correlated incidents |
| `kubeguard healing` | `status`, `history` | View auto-healing policy and execution history |
| `kubeguard model` | `status`, `list`, `rollback`, `runs`, `evaluate`, `approve` | Manage ML model registry and governance lifecycle |
| `kubeguard backup` | `create`, `verify`, `restore` | Transactional backup, SHA-256 verification, and restore |
| `kubeguard fleet` | `clusters`, `health`, `incidents`, `models`, `rollout-create`, `rollout-approve`, `rollout-rollback`, `policy-list`, `policy-validate`, `policy-rollback` | Multi-cluster fleet observability, model rollouts, and policy governance |
