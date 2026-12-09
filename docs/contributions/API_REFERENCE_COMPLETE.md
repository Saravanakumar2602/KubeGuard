# KubeGuard AI — Complete REST API & Fleet Endpoint Reference

This document provides a complete, endpoint-by-endpoint reference for the **KubeGuard AI Prediction Service** FastAPI application (`version: 0.1.6`), as implemented in [`prediction-service/src/api.py`](../../prediction-service/src/api.py) and [`prediction-service/src/fleet/protocol.py`](../../prediction-service/src/fleet/protocol.py).

It complements the core overview in [`docs/06_API_Documentation.md`](../06_API_Documentation.md) by documenting **all operational, auto-healing, ML governance, and multi-cluster fleet endpoints**.

---

## Table of Contents

1. [Base URL, OpenAPI & Authentication](#1-base-url-openapi--authentication)
2. [System Health, Readiness, Diagnostics & Metrics](#2-system-health-readiness-diagnostics--metrics)
3. [Pod Risk Prediction](#3-pod-risk-prediction)
4. [Incident Correlation Endpoints](#4-incident-correlation-endpoints)
5. [Auto-Healing Endpoints](#5-auto-healing-endpoints)
6. [ML Model Registry & Governance Endpoints](#6-ml-model-registry--governance-endpoints)
7. [Multi-Cluster Fleet Observability Endpoints](#7-multi-cluster-fleet-observability-endpoints)
8. [Fleet Model Distribution & Rollout Endpoints](#8-fleet-model-distribution--rollout-endpoints)
9. [Fleet Declarative Policy Governance & Reconciliation Endpoints](#9-fleet-declarative-policy-governance--reconciliation-endpoints)
10. [Quick Reference Examples (curl & PowerShell)](#10-quick-reference-examples-curl--powershell)

---

## 1. Base URL, OpenAPI & Authentication

- **Default Service Port**: `8000` (ClusterIP service in Kubernetes, or `http://localhost:8000` via `kubectl port-forward`).
- **Interactive API Docs**: FastAPI exposes Swagger UI at `/docs` and OpenAPI JSON at `/openapi.json`.

### Authentication Modes

KubeGuard supports two independent token checks implemented with constant-time comparison (`secrets.compare_digest` for core API auth; `FleetAuthorizer.verify_token` for fleet auth):

| Dependency | Applies To | Activation Condition | Accepted Headers | Failure Response |
| :--- | :--- | :--- | :--- | :--- |
| None (Open) | `/health`, `/ready`, `/diagnostics`, `/metrics` | Always open for probes and Prometheus scraping | N/A | N/A |
| `verify_api_token` | `/predict/*`, `/incidents*`, `/healing*`, `/model*` | `API_AUTH_ENABLED=true` (requires non-empty `API_TOKEN`) | `Authorization: Bearer <token>` **or** `X-API-Token: <token>` | `401 Unauthorized` (`WWW-Authenticate: Bearer`) |
| `verify_fleet_auth` | `/fleet/*` | `API_AUTH_ENABLED=true` **or** `FLEET_AUTH_TOKEN` is non-empty | `Authorization: Bearer <token>` **or** `X-API-Token: <token>` | `401 Unauthorized` (`WWW-Authenticate: Bearer`) |

> **Startup Fail-Fast**: If `API_AUTH_ENABLED=true` and `API_TOKEN` is empty, `KubeGuardConfig.from_env()` raises a `ValueError` during service startup.

---

## 2. System Health, Readiness, Diagnostics & Metrics

### `GET /health`
Verifies FastAPI process vitality, background monitoring worker freshness, and active ML model provenance.

- **Auth**: None
- **Status Codes**: `200 OK`
- **Response Fields**:
  - `status` (`string`): Always `"healthy"` when the HTTP server is responsive.
  - `worker` (`string`): `"healthy"` or `"degraded"` (set to `"degraded"` if `now - worker.last_success_timestamp > WORKER_HEALTH_TIMEOUT_SECONDS`).
  - `model_source` (`string`): Active detector source (e.g., `"bootstrap"`, `"historical"`, `"none"`).
  - `model_version` (`integer`): Active in-memory Isolation Forest version number.

```json
{
  "status": "healthy",
  "worker": "healthy",
  "model_source": "historical",
  "model_version": 3
}
```

### `GET /ready`
Kubernetes readiness probe verifying database connectivity and background worker thread liveness.

- **Auth**: None
- **Status Codes**:
  - `200 OK` when `orchestrator.backend.is_healthy()` is `True` and `worker._thread.is_alive()` is `True`.
  - `503 Service Unavailable` otherwise.

**200 Response:**
```json
{
  "status": "ready",
  "database": "connected",
  "backend": "sqlite"
}
```

**503 Response:**
```json
{
  "status": "not_ready",
  "database": "unreachable",
  "worker": "stopped",
  "backend": "postgresql"
}
```

### `GET /diagnostics`
Runs comprehensive operator diagnostic checks across all KubeGuard subsystems.

- **Auth**: None
- **Summary**: `Run comprehensive operator diagnostic checks`
- **Status Codes**:
  - `200 OK` when `overall` is `"HEALTHY"` or `"DEGRADED"`.
  - `503 Service Unavailable` when `overall` is `"UNHEALTHY"` (`database` is `"UNHEALTHY"`, `worker` is `"UNHEALTHY"`, or `model_integrity` is `"CORRUPTED"`).
- **Check Values**:
  - `checks.api`: `"HEALTHY"`
  - `checks.database`: `"HEALTHY"` | `"UNHEALTHY"`
  - `checks.prometheus`: `"HEALTHY"` | `"DEGRADED"` | `"UNREACHABLE"`
  - `checks.kubernetes_api`: `"HEALTHY"`
  - `checks.worker`: `"HEALTHY"` | `"DEGRADED"` | `"UNHEALTHY"`
  - `checks.active_model`: `"v<version>"`
  - `checks.model_integrity`: `"VERIFIED"` | `"CORRUPTED"` | `"BOOTSTRAP"` | `"UNKNOWN"`
  - `checks.fleet`: `"DISABLED"` | `"ACTIVE (AGENT)"` | `"ACTIVE (HUB)"`
  - `checks.healing`: `"DISABLED"` | `"DRY-RUN"` | `"ACTIVE"`
  - `checks.configuration`: `"VALID"`

```json
{
  "overall": "HEALTHY",
  "timestamp": "2026-12-09T10:00:00Z",
  "checks": {
    "api": "HEALTHY",
    "database": "HEALTHY",
    "prometheus": "HEALTHY",
    "kubernetes_api": "HEALTHY",
    "worker": "HEALTHY",
    "active_model": "v2",
    "model_integrity": "VERIFIED",
    "fleet": "DISABLED",
    "healing": "DRY-RUN",
    "configuration": "VALID"
  },
  "details": {
    "database_backend": "sqlite",
    "worker_running": true,
    "model_source": "historical",
    "replica_count": 1
  }
}
```

### `GET /metrics`
Exposes Prometheus telemetry in OpenMetrics/Prometheus text exposition format (`CONTENT_TYPE_LATEST`).

- **Auth**: None
- **Status Codes**: `200 OK`

---

## 3. Pod Risk Prediction

### `GET /predict/{namespace}/{pod}`
Fetches current and historical Prometheus metrics for the target pod, calculates the 11-feature vector, runs Isolation Forest anomaly detection, evaluates deterministic rules in `RuleEngine`, updates Prometheus gauges/counters, and feeds incident correlation.

- **Auth**: `verify_api_token`
- **Path Parameters**:
  - `namespace` (`string`, required, `min_length=1`): Target Kubernetes namespace.
  - `pod` (`string`, required, `min_length=1`): Target pod name.
- **Response Model**: `RiskPredictionResponse`
  - `pod` (`string`)
  - `namespace` (`string`)
  - `risk_level` (`string`): `"LOW"`, `"MEDIUM"`, or `"HIGH"`
  - `risk_score` (`integer`): `0` to `100`
  - `reasons` (`array[string]`): Human-readable reasons for triggered rules or anomaly signals
  - `recommendation` (`string`): Advisory remediation recommendation
- **Status Codes**:
  - `200 OK`: Prediction succeeded.
  - `404 Not Found`: Pod not found in Prometheus metrics (`PodNotFoundError`).
  - `503 Service Unavailable`: Prometheus backend unreachable (`PrometheusConnectionError`).
  - `500 Internal Server Error`: Unexpected prediction pipeline failure.

```json
{
  "pod": "api-server-7b9d4c6f8b-x9k2m",
  "namespace": "demo",
  "risk_level": "HIGH",
  "risk_score": 85,
  "reasons": [
    "Unusual resource behavior detected by the anomaly model.",
    "Memory usage is increasing significantly over time (trend: 18432.50 bytes/sec)."
  ],
  "recommendation": "Inspect container memory limits and investigate potential memory leak."
}
```

---

## 4. Incident Correlation Endpoints

| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/incidents` | `verify_api_token` | List recent active or resolved incidents |
| `GET` | `/incidents/{incident_id:path}` | `verify_api_token` | Get full incident context (signals, timeline events, correlated Alertmanager alerts) |
| `GET` | `/incidents/{incident_id:path}/healing` | `verify_api_token` | Get auto-healing attempt history for a specific incident |

### `GET /incidents`
- **Query Parameters**:
  - `namespace` (`string`, optional): Filter incidents by namespace.
  - `status` (`string`, optional): Filter by incident status (e.g., `"active"`, `"resolved"`).
  - `limit` (`integer`, optional, default `50`): Clamped server-side to `[1, 200]`.

### `GET /incidents/{incident_id:path}`
- **Path Parameter**: `incident_id` (`string`, supports `/` characters via `:path` converter, e.g., `demo/pod-1/1786689500`).
- **Status Codes**: `200 OK` | `404 Not Found` (`Incident '<id>' not found.`).

### `GET /incidents/{incident_id:path}/healing`
- **Path Parameter**: `incident_id` (`string`).
- **Behavior**: Returns up to `100` healing attempt records associated with the incident.

---

## 5. Auto-Healing Endpoints

| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/healing/status` | `verify_api_token` | Return current auto-healing engine policy configuration and safety guardrails |
| `GET` | `/healing/history` | `verify_api_token` | Query recent auto-healing attempt records |

### `GET /healing/status`
Returns the effective runtime policy from `KubeGuardConfig`:
- `enabled` (`boolean`)
- `mode` (`string`): `"DRY-RUN"` or `"ACTIVE"`
- `require_high_risk` (`boolean`)
- `min_incident_age_seconds` (`float`)
- `cooldown_seconds` (`float`)
- `max_actions_per_hour` (`integer`)
- `allowed_actions` (`array[string]`)
- `excluded_namespaces` (`array[string]`)
- `excluded_workloads` (`array[string]`)

### `GET /healing/history`
- **Query Parameters**:
  - `incident_id` (`string`, optional): Filter attempts by incident ID.
  - `limit` (`integer`, optional, default `50`): Clamped server-side to `[1, 200]`.

---

## 6. ML Model Registry & Governance Endpoints

All `/model*` endpoints require `verify_api_token` when `API_AUTH_ENABLED=true`.

| Method | Path | Query / Body Params | Success Code | Description |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/model` | — | `200 OK` | Summary `ModelInfoResponse` (`source`, `version`, `trained_at`, `training_samples`, `feature_count`) |
| `GET` | `/model/active` | — | `200 OK` | Detailed `ModelVersionRecord` for the active model; returns `status: "DISK_FALLBACK"` with computed SHA-256 if fitted from disk without an active registry entry, or `404` if unfitted |
| `GET` | `/model/history` | `limit` (default `50`, clamped `1..200`) | `200 OK` | List registered model versions ordered by `model_version` descending |
| `POST` | `/model/{version}/activate` | Path `version: int` | `200 OK` | Promote version to `ACTIVE` and synchronize in-memory detector (`400` on failure) |
| `POST` | `/model/rollback` | Query `target_version: int \| None` | `200 OK` | Roll back active model to previous valid version or specified `target_version` (`400` if no valid target) |
| `GET` | `/model/runs` | `limit` (default `20`, clamped `1..100`) | `200 OK` | List training run execution records (`run_id`, `status`, `sample_count`, timestamps) |
| `GET` | `/model/evaluations` | `version: int \| None`, `limit` (default `20`, clamped `1..100`) | `200 OK` | List candidate evaluation records (`anomaly_rate_candidate`, `anomaly_disagreement_rate`, `score_distribution_delta`, `result`) |
| `GET` | `/model/audit` | `limit` (default `50`, clamped `1..200`) | `200 OK` | List model governance audit trail entries |
| `POST` | `/model/{version}/evaluate` | Path `version: int` | `200 OK` | Evaluate candidate artifact from `artifact_store` against stored historical features and active baseline (`404` if missing, `400` if corrupted payload) |
| `POST` | `/model/{version}/approve` | Path `version: int`, Query `operator: str = "admin"` | `200 OK` | Approve and promote candidate version (`bypass_cooldown=True`, `promoted_by="approve-by-<operator>"`) and synchronize detector |

---

## 7. Multi-Cluster Fleet Observability Endpoints

All `/fleet/*` endpoints are protected by `verify_fleet_auth`.

| Method | Path | Purpose |
| :--- | :--- | :--- |
| `POST` | `/fleet/clusters/register` | Register or update an edge cluster agent in `fleet_clusters` |
| `POST` | `/fleet/clusters/{cluster_id}/heartbeat` | Record agent heartbeat timestamp and health status |
| `POST` | `/fleet/clusters/{cluster_id}/sync` | Idempotently ingest telemetry and incident batch (`cluster_id + local_incident_id`) |
| `GET` | `/fleet/clusters` | List registered clusters (updates online/degraded/offline statuses first) |
| `GET` | `/fleet/clusters/{cluster_id}` | Retrieve metadata and status for a specific cluster (`404` if not found) |
| `GET` | `/fleet/health` | Aggregated count of total, online, degraded, and offline clusters |
| `GET` | `/fleet/incidents` | Query aggregated fleet-wide incidents with pagination |
| `GET` | `/fleet/metrics` | Aggregated fleet health summary and database backend type |

### Payload Schemas

#### `ClusterRegistrationRequest` (`POST /fleet/clusters/register`)
```json
{
  "cluster_id": "prod-us-east-1",
  "cluster_name": "production-east",
  "region": "us-east-1",
  "environment": "production",
  "kubernetes_version": "v1.29.2",
  "kubeguard_version": "0.1.6",
  "capabilities": ["telemetry", "incidents", "model_eval"]
}
```

#### `HeartbeatPayload` (`POST /fleet/clusters/{cluster_id}/heartbeat`)
```json
{
  "cluster_id": "prod-us-east-1",
  "timestamp": 1786689500.0,
  "agent_version": "0.1.6",
  "kubernetes_version": "v1.29.2",
  "health_status": "HEALTHY",
  "sync_sequence": 42,
  "details": {}
}
```
> Note: The path parameter `cluster_id` overrides `payload.cluster_id` server-side.

#### Query Parameters
- `GET /fleet/clusters`: `region` (`string | None`), `status` (`ONLINE`, `DEGRADED`, `OFFLINE`, `DISABLED`, `UNKNOWN`).
- `GET /fleet/incidents`: `cluster_id` (`string | None`), `risk_level` (`LOW`, `MEDIUM`, `HIGH`), `limit` (default `50`, clamped `1..200`), `offset` (default `0`, `>= 0`).

---

## 8. Fleet Model Distribution & Rollout Endpoints

These endpoints coordinate Hub-to-Agent ML model distribution (`fleet.modelDistribution`) while preserving local agent execution authority.

| Method | Path | Params / Body | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/fleet/models` | — | Overview of `active_model_version`, `feature_schema_version` (`"1.0.0"`), `rollout_count`, and `cluster_distribution` |
| `GET` | `/fleet/rollouts` | — | List all fleet model rollouts |
| `POST` | `/fleet/rollouts` | `CreateRolloutRequest` | Create a new fleet model rollout (`400` on `ValueError`) |
| `GET` | `/fleet/rollouts/{rollout_id:path}` | Path `rollout_id` | Get rollout details (`404` if not found) |
| `POST` | `/fleet/rollouts/{rollout_id:path}/approve` | Query `actor: str = "admin"` | Approve rollout for distribution |
| `POST` | `/fleet/rollouts/{rollout_id:path}/pause` | Query `actor: str = "admin"` | Pause an ongoing rollout |
| `POST` | `/fleet/rollouts/{rollout_id:path}/resume` | Query `actor: str = "admin"` | Resume a paused rollout |
| `POST` | `/fleet/rollouts/{rollout_id:path}/cancel` | Query `actor: str = "admin"` | Cancel a rollout |
| `POST` | `/fleet/models/rollback` | `RollbackModelRequest` | Roll back model version for a specific `cluster_id` |
| `GET` | `/fleet/models/cluster-states` | Query `rollout_id`, `cluster_id` | Inspect per-cluster desired vs. actual model states |

### `CreateRolloutRequest`
```json
{
  "model_version": 4,
  "strategy": "CANARY",
  "target_clusters": ["staging-1", "prod-1"],
  "rollout_percentage": 25,
  "auto_approve": false,
  "actor": "sre-lead"
}
```
- Supported `strategy` values: `"SINGLE_CLUSTER"`, `"CANARY"`, `"PROGRESSIVE"`, `"ALL_CLUSTERS"`.
- If `target_clusters` is empty (`[]`), the API automatically targets all registered clusters (or `["default-cluster"]` if none are registered).
- `rollout_percentage` is validated to `1 <= rollout_percentage <= 100`.

### `RollbackModelRequest`
```json
{
  "cluster_id": "prod-1",
  "target_version": 3,
  "actor": "sre-lead"
}
```

---

## 9. Fleet Declarative Policy Governance & Reconciliation Endpoints

These endpoints manage versioned declarative policies (`schema_version: 1`), dry-run diffs, rollouts, drift reconciliation, and governance audit trails.

| Method | Path | Params / Body | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/fleet/policies` | Query `policy_id: str \| None` | List registered fleet policies |
| `GET` | `/fleet/policies/{policy_id:path}/versions` | Path `policy_id` | List all versions for a policy (`404` if none) |
| `POST` | `/fleet/policies` | `CreatePolicyRequest` | Validate, checksum (canonical SHA-256), and store a new policy version |
| `POST` | `/fleet/policies/{policy_id:path}/validate` | Raw JSON `Dict[str, Any]` | Dry-run validation of policy schema, types, bounds, and forbidden actions |
| `POST` | `/fleet/policies/{policy_id:path}/diff` | `DiffPolicyRequest` (`version1`, `version2`) | Diff two policy versions |
| `POST` | `/fleet/policies/{policy_id:path}/rollouts` | `CreatePolicyRolloutRequest` | Create a policy rollout across target clusters |
| `POST` | `/fleet/policies/rollouts/{rollout_id:path}/approve` | Query `actor: str = "admin"` | Approve a policy rollout |
| `POST` | `/fleet/policies/rollback` | `RollbackPolicyRequest` | Roll back policy version for a target cluster |
| `GET` | `/fleet/policies/cluster-states` | Query `rollout_id`, `cluster_id` | Inspect per-cluster desired vs. actual policy versions |
| `POST` | `/fleet/reconcile` | — | Trigger an explicit desired-vs-actual state reconciliation sweep |
| `GET` | `/fleet/audit` | Query `entity_type`, `entity_id`, `limit` (`1..200`) | Query fleet governance audit trail |

### Policy Validation Rules (`validate_policy_schema`)
- Payload must be a JSON object with `schema_version: 1`.
- Optional `healing` object validates:
  - `cooldown`: non-negative number (`>= 0`).
  - `maxActionsPerHour`: non-negative integer (`>= 0`).
  - `allowedActions`: restricted to `{"restart", "rollout_restart", "evict", "webhook"}`.
- `POST /fleet/policies/{policy_id}/validate` returns:
  - `{"status": "VALIDATED", "valid": true, "reason": "..."}` on success, or
  - `{"status": "REJECTED", "valid": false, "reason": "..."}` on schema/safety failure.

---

## 10. Quick Reference Examples (`curl` & PowerShell)

### Bash / `curl`
```bash
# 1. Check comprehensive diagnostics
curl -s http://localhost:8000/diagnostics | jq .

# 2. Predict pod risk with Bearer auth
curl -s -H "Authorization: Bearer $KUBEGUARD_API_TOKEN" \
  http://localhost:8000/predict/demo/demo-nginx-pod | jq .

# 3. Inspect active model and recent governance evaluations
curl -s -H "X-API-Token: $KUBEGUARD_API_TOKEN" \
  http://localhost:8000/model/active | jq .

# 4. Trigger fleet state reconciliation
curl -s -X POST -H "Authorization: Bearer $KUBEGUARD_FLEET_TOKEN" \
  http://localhost:8000/fleet/reconcile | jq .
```

### Windows PowerShell (`Invoke-RestMethod`)
```powershell
$headers = @{ "Authorization" = "Bearer $env:KUBEGUARD_API_TOKEN" }

# 1. Diagnostics
Invoke-RestMethod -Uri "http://localhost:8000/diagnostics" -Method Get

# 2. List active high-limit incidents
Invoke-RestMethod -Uri "http://localhost:8000/incidents?status=active&limit=20" -Headers $headers -Method Get

# 3. Check auto-healing configuration
Invoke-RestMethod -Uri "http://localhost:8000/healing/status" -Headers $headers -Method Get
```
