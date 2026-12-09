# KubeGuard AI — Operator Runbook & Troubleshooting Matrix

This operational runbook provides step-by-step triage procedures, failure mode matrices, background worker lifecycle internals, ML governance evaluation gates, and SQLite/PostgreSQL recovery steps grounded in the **KubeGuard AI** runtime implementation.

---

## Table of Contents

1. [MonitoringWorker Execution Loop & Lifecycle](#1-monitoringworker-execution-loop--lifecycle)
2. [Startup Fail-Fast Error Matrix](#2-startup-fail-fast-error-matrix)
3. [Runtime Failure & Degradation Triage Matrix](#3-runtime-failure--degradation-triage-matrix)
4. [SQLite Permissions & Write-Access Diagnostics](#4-sqlite-permissions--write-access-diagnostics)
5. [PostgreSQL Connection Pool & HA Lock Troubleshooting](#5-postgresql-connection-pool--ha-lock-troubleshooting)
6. [ML Model Evaluation & Promotion Gate Troubleshooting](#6-ml-model-evaluation--promotion-gate-troubleshooting)
7. [Operator Diagnostic Playbook (`kubeguard` & `kubectl`)](#7-operator-diagnostic-playbook-kubeguard--kubectl)

---

## 1. `MonitoringWorker` Execution Loop & Lifecycle

Implemented in [`prediction-service/src/worker.py`](../../prediction-service/src/worker.py), `MonitoringWorker` runs as a daemon thread (`KubeGuardMonitoringWorker`) started by FastAPI's `lifespan` context manager.

### Step-by-Step Cycle Order
1. **Startup Stabilization**: Waits `5` seconds after thread launch to allow Prometheus and cluster networking to stabilize.
2. **Replica Model Synchronization**: Calls `orchestrator.sync_active_model()` so multi-replica deployments automatically load newly promoted `ACTIVE` models from the registry.
3. **Detector Initialization Check**: If `orchestrator.detector.is_fitted` is `False`, runs `orchestrator.initialize_model()`.
4. **Namespace Pod Discovery**: Iterates over `MONITOR_NAMESPACES` and calls `collector._discover_pods(ns)` (`kube_pod_info`). Prometheus failures in one namespace are logged without aborting other namespaces.
5. **Per-Pod Prediction Isolation**: Evaluates each `(pod_name, ns)` via `orchestrator.predict(namespace=ns, pod=pod_name)`. Individual pod failures increment `kubeguard_pod_predictions_total{result="failure"}` and are isolated from the rest of the cycle.
6. **Stale Metrics & Alert Correlation**:
   - Calls `cleanup_stale_metrics(active_pods)` to remove metrics for terminated pods.
   - Calls `incident_manager.correlate_alerts()` against `ALERTMANAGER_URL`.
7. **Auto-Healing Scan**: Iterates over `status="active"` incidents and invokes `healing_engine.process_incident(...)`, recording `DRY_RUN`, `SUCCEEDED`, or `FAILED` attempts in `incident_store`.
8. **Success Timestamp & Telemetry**: Updates `last_success_timestamp`, `kubeguard_worker_last_success_timestamp`, `kubeguard_worker_pods_evaluated`, and `kubeguard_monitoring_cycle_duration_seconds`.
9. **Scheduled Retraining (every `MODEL_RETRAIN_INTERVAL_SECONDS`)**:
   - Runs **only** when `ML_RETRAINING_ENABLED=true` and `feature_store.count_features() >= MIN_TRAINING_SAMPLES`.
   - Acquires distributed lock `model_training_lock` (`ttl_seconds=300.0`) so only one replica trains at a time.
10. **Retention Cleanup (every `21600s` / 6 hours)**:
    - Purges old features (`FEATURE_RETENTION_DAYS`), old resolved incidents (`INCIDENT_RETENTION_DAYS`), and superseded model artifacts beyond `ML_KEEP_VERSIONS`.

---

## 2. Startup Fail-Fast Error Matrix

`KubeGuardConfig.from_env()` in [`prediction-service/src/config.py`](../../prediction-service/src/config.py) validates invariants before FastAPI binds port `8000`. If a pod enters `CrashLoopBackOff` immediately after deployment, check container logs for these exact `ValueError` messages:

| Failure Condition | Exact Error Message Pattern | Resolution |
| :--- | :--- | :--- |
| Multi-replica SQLite | `PostgreSQL is required for multi-replica KubeGuard deployments` | Set `REPLICA_COUNT=1` or configure `DATABASE_BACKEND=postgresql` |
| Missing Postgres Host | `DATABASE_HOST must be provided when DATABASE_BACKEND=postgresql.` | Set `database.postgresql.host` / `DATABASE_HOST` |
| Auth Enabled Without Token | `API_TOKEN must be provided when API_AUTH_ENABLED=true.` | Provide `auth.token` or `auth.existingSecret` (`api-token`) |
| Invalid Interval / Retention / Samples | `Invalid MONITOR_INTERVAL_SECONDS...` / `FEATURE_RETENTION_DAYS...` / `MIN_TRAINING_SAMPLES...` | Ensure intervals are `> 0` and integer counts are `>= 1` |
| Invalid Log Level / Format | `Invalid LOG_LEVEL...` / `Invalid LOG_FORMAT...` | Use `DEBUG\|INFO\|WARNING\|ERROR\|CRITICAL` and `text\|json` |
| Invalid Webhook URL | `WEBHOOK_URL must be provided...` / `must start with http:// or https://.` | Supply valid HTTP/HTTPS `WEBHOOK_URL` when `WEBHOOK_ENABLED=true` |
| Invalid Fleet Agent Config | `Invalid FLEET_ROLE...` / `FLEET_HUB_URL must be provided...` | Set `FLEET_ROLE` to `agent` or `hub`; provide `FLEET_HUB_URL` for agents |

---

## 3. Runtime Failure & Degradation Triage Matrix

| Symptom / Probe Signal | Root Cause | Verification Command | Remediation |
| :--- | :--- | :--- | :--- |
| `/health` shows `"worker": "degraded"` | Last successful monitoring cycle exceeded `WORKER_HEALTH_TIMEOUT_SECONDS` (default `90s`) | `kubectl logs -n kubeguard deploy/kubeguard --tail=100` | Check Prometheus latency, large pod counts, or increase `worker.healthTimeoutSeconds` |
| `/ready` returns `503` (`database: unreachable`) | SQLite file lock/permission error or PostgreSQL outage | `kubeguard diagnostics` | Check PVC mount permissions (UID `10001`) or PostgreSQL connectivity |
| `/ready` returns `503` (`worker: stopped`) | Background `KubeGuardMonitoringWorker` thread exited unexpectedly | `kubectl logs -n kubeguard -l app.kubernetes.io/name=kubeguard` | Inspect unhandled exception trace and restart pod |
| `/diagnostics` shows `prometheus: UNREACHABLE` | `PROMETHEUS_URL` incorrect, DNS failure, or `NetworkPolicy` blocking egress | `kubectl exec` or test `PROMETHEUS_URL/api/v1/query?query=up` | Verify `prometheus.url` in `values.yaml` and `networkPolicy` egress rules |
| `/diagnostics` shows `model_integrity: CORRUPTED` | On-disk `.joblib` SHA-256 mismatch vs. registry record | `kubeguard model status` | Roll back via `kubeguard model rollback` or remove corrupted cache and re-sync |
| `/predict/{ns}/{pod}` returns `404` | Pod not returned by `kube_pod_info{namespace="..."}` in Prometheus | `kubectl get pods -n <ns>` | Confirm pod exists and `kube-state-metrics` is scraped by Prometheus |
| `/predict/{ns}/{pod}` returns `503` | `PrometheusConnectionError` raised while querying metrics | `kubeguard diagnostics` | Restore Prometheus service or port-forward |
| `/model/active` returns `status: DISK_FALLBACK` | In-memory detector fitted from disk artifact without active `model_versions` DB row | `kubeguard model list` | Expected after disk-only bootstrap; promote/register a version to persist registry state |

---

## 4. SQLite Permissions & Write-Access Diagnostics

Implemented in [`SQLiteBackend`](../../prediction-service/src/storage/sqlite_backend.py):

1. **Startup Write Verification (`_verify_write_access`)**:
   - Attempts to create and remove `<db_path>.tmp_write_test`.
   - Checks `os.W_OK` on both the parent directory and existing `.db` file (attempting `os.chmod(..., 0o664)` if needed).
   - Raises `PermissionError` including the process UID (`10001` in containers) if the volume is read-only.
2. **PRAGMA Settings (`_get_connection`)**:
   - `PRAGMA journal_mode=WAL;`
   - `PRAGMA busy_timeout=5000;`
   - `PRAGMA foreign_keys=ON;`
3. **Kubernetes PVC Checklist**:
   - Ensure `podSecurityContext.fsGroup: 10001` matches `runAsUser: 10001`.
   - Ensure `persistence.accessMode` (`ReadWriteOnce`) is not mounted across two pods simultaneously (`replicaCount` must be `1` for SQLite).

---

## 5. PostgreSQL Connection Pool & HA Lock Troubleshooting

Implemented in [`PostgresBackend`](../../prediction-service/src/storage/postgres_backend.py):

- Uses `psycopg2.pool.ThreadedConnectionPool` with `minconn=1` and `maxconn = pool_size + max_overflow` (default `5 + 10 = 15`; production overlay `10 + 20 = 30`).
- Automatically translates SQLite-style `?` parameter placeholders to psycopg2 `%s` via `_convert_query()`.
- **Distributed Locks (`acquire_lock`)**: Uses atomic `INSERT ... ON CONFLICT DO UPDATE` on the `healing_locks` table with `ttl_seconds` (default `60.0` for healing, `300.0` for model retraining).
- **Common Issues**:
  - `PostgreSQL connection pool unavailable`: Check `DATABASE_HOST`, `DATABASE_PORT`, `DATABASE_SSLMODE` (`disable` vs `require`), and secret key `db-password`.
  - Contended retraining or healing locks: Check `kubeguard_db_lock_conflicts_total` and `kubeguard_lock_recovery_total` metrics at `/metrics`.

---

## 6. ML Model Evaluation & Promotion Gate Troubleshooting

Implemented in [`ModelEvaluator`](../../prediction-service/src/model_evaluator.py):

When `POST /model/{version}/evaluate` or `kubeguard model evaluate <version>` returns `result: "FAIL"`, inspect `details.failure_reasons` against these exact evaluation thresholds:

| Gate | Default Threshold | Failure Reason |
| :--- | :--- | :--- |
| **Minimum Sample Count** | `min_evaluation_samples = 5` | `Insufficient evaluation samples (<count> < required 5).` |
| **Maximum Candidate Anomaly Rate** | `0.50` (`50%`) | `Candidate anomaly rate too high (<rate> > 50.00%).` |
| **Anomaly Rate Drift vs. Baseline** | `max_anomaly_rate_delta = 0.15` (`15%`) | `Anomaly rate delta (<delta>) exceeds allowed max (15.00%).` |
| **Prediction Disagreement vs. Baseline** | `max_disagreement_rate = 0.30` (`30%`) | `Prediction disagreement rate (<rate>) exceeds allowed max (30.00%).` |

If a candidate fails evaluation due to transient workload spikes during training, keep the current `ACTIVE` baseline running and wait for the next scheduled retraining window, or inspect training runs with `kubeguard model runs`.

---

## 7. Operator Diagnostic Playbook (`kubeguard` & `kubectl`)

```bash
# 1. Verify CLI and cluster release status
kubeguard version
kubeguard status -n kubeguard

# 2. Run end-to-end platform diagnostics
kubeguard health -n kubeguard
kubeguard diagnostics -n kubeguard

# 3. Inspect monitored pod risk scores, active alerts, and incidents
kubeguard pods -n kubeguard
kubeguard alerts -n kubeguard
kubeguard incidents -n kubeguard

# 4. Inspect auto-healing state and model registry
kubeguard healing status -n kubeguard
kubeguard healing history -n kubeguard
kubeguard model status -n kubeguard
kubeguard model list -n kubeguard

# 5. Inspect Kubernetes pod events and logs directly
kubectl get events -n kubeguard --sort-by=.lastTimestamp
kubectl logs -n kubeguard -l app.kubernetes.io/name=kubeguard --tail=200
```
