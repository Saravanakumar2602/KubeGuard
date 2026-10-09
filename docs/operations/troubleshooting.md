# KubeGuard Troubleshooting Guide

Common failure modes and operational troubleshooting steps for KubeGuard AI.

---

## 1. Startup Failures (`CrashLoopBackOff`)

### Symptom: `ValueError: PostgreSQL is required for multi-replica KubeGuard deployments`
- **Cause**: `DATABASE_BACKEND` is set to `sqlite` while `REPLICA_COUNT` is greater than 1.
- **Remediation**: SQLite supports single-replica mode only. Set `replicaCount: 1` or switch to PostgreSQL (`database.backend=postgresql`).

### Symptom: `ValueError: API_TOKEN must be provided when API_AUTH_ENABLED=true`
- **Cause**: Authentication is enabled but no API token or secret was configured.
- **Remediation**: Provide `API_TOKEN` environment variable or set `auth.existingSecret` in `values.yaml`.

---

## 2. Worker Status `DEGRADED` or `UNHEALTHY`

### Symptom: `Worker: DEGRADED` in `kubeguard diagnostics`
- **Cause**: The background monitoring worker cycle exceeded `WORKER_HEALTH_TIMEOUT_SECONDS` (default: 90s).
- **Remediation**:
  1. Check Prometheus connectivity and query latency.
  2. Increase `WORKER_HEALTH_TIMEOUT_SECONDS` if monitoring large clusters with 500+ pods.

---

## 3. Prometheus Telemetry Failures

### Symptom: `Prometheus: UNREACHABLE`
- **Cause**: Prometheus endpoint is misconfigured or network policy blocks connection.
- **Remediation**: Verify `PROMETHEUS_URL` in `values.yaml` (default: `http://kube-prometheus-stack-prometheus.monitoring.svc:9090`).
