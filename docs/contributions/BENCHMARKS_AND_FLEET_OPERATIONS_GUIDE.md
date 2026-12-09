# KubeGuard AI — Performance Benchmarks & Multi-Cluster Fleet Operations Guide

This guide covers the **Phase 33 Performance Benchmarking Suite** under [`benchmarks/`](../../benchmarks/) and the operational mechanics of **Multi-Cluster Fleet Observability, Model Distribution, Policy Governance, and State Reconciliation** under [`prediction-service/src/fleet/`](../../prediction-service/src/fleet/).

---

## Table of Contents

1. [Benchmarking Suite Architecture (`benchmarks/`)](#1-benchmarking-suite-architecture-benchmarks)
2. [Benchmark Scenarios & Synthetic Generators](#2-benchmark-scenarios--synthetic-generators)
3. [Running Benchmarks & Analyzing Schema v1.0 Results](#3-running-benchmarks--analyzing-schema-v10-results)
4. [Multi-Cluster Fleet Hub-and-Spoke Architecture](#4-multi-cluster-fleet-hub-and-spoke-architecture)
5. [Fleet Model Distribution Strategies & State Machine](#5-fleet-model-distribution-strategies--state-machine)
6. [Fleet Declarative Policy Governance & Reconciliation](#6-fleet-declarative-policy-governance--reconciliation)
7. [Fleet CLI Operations Playbook](#7-fleet-cli-operations-playbook)

---

## 1. Benchmarking Suite Architecture (`benchmarks/`)

Defined in [`benchmarks/README.md`](../../benchmarks/README.md), the benchmarking suite provides reproducible offline and cluster-integrated performance measurements:

| Component | Path | Role |
| :--- | :--- | :--- |
| **Runner** | `benchmarks/harness/runner.py` | CLI orchestrator executing single or `all` scenarios |
| **Measurements** | `benchmarks/harness/measurements.py` | Wall-clock timing, latency percentiles (`p50`, `p90`, `p95`, `p99`, `max`), throughput, and peak RSS memory tracking |
| **Result Schema** | `benchmarks/harness/schema.py` | Standardized JSON Schema `v1.0` serializer writing to `benchmarks/results/` |
| **Environment Collector** | `benchmarks/harness/environment.py` | Captures OS, Python version, CPU count, database backend, and cluster mode |
| **Configs** | `benchmarks/config/baseline.yaml`, `stress.yaml` | Baseline and high-concurrency parameter profiles |

### Execution Modes
- **Mode A (Offline)**: Uses synthetic metric, incident, and fleet event generators locally without requiring Kubernetes or Prometheus.
- **Mode B (Integration)**: Executes against live Kubernetes, Prometheus, and PostgreSQL dependencies.

---

## 2. Benchmark Scenarios & Synthetic Generators

### Generators (`benchmarks/generators/`)
- `metrics_generator.py`: Produces synthetic pod CPU, memory, and restart time-series histories.
- `incident_generator.py`: Produces synthetic incidents and diagnostic signals.
- `fleet_event_generator.py`: Produces synthetic multi-cluster heartbeats and telemetry batches.

### Scenarios (`benchmarks/scenarios/`)

| Scenario File | CLI Name / Scope | Measured Subsystem |
| :--- | :--- | :--- |
| `feature_extraction.py` | `feature-extraction` | CPU/memory aggregation and linear regression trend computation |
| `anomaly_detection.py` | `anomaly-detection` | `IsolationForestDetector` inference latency and throughput |
| `database.py` | `database` | SQLite / PostgreSQL transactional write and read performance |
| `api_latency.py` | `api-latency` | FastAPI HTTP request latency and throughput |
| `fleet_sync.py` | `fleet-sync` | Fleet Hub batch ingestion and idempotent incident synchronization |
| `prometheus_queries.py` | `prometheus-queries` | PromQL query parsing and response mapping |
| `incident_pipeline.py` | `incident-pipeline` | End-to-end `IncidentManager` and `IncidentStore` persistence |
| `mixed_load.py` | `mixed-load` | Combined concurrent workload simulation |
| `sustained_load.py` | `sustained-load` | Longer-duration stability and memory RSS behavior |

---

## 3. Running Benchmarks & Analyzing Schema v1.0 Results

### CLI Execution Examples
```bash
# Run all offline scenarios for 100 pods
python -m benchmarks.harness.runner --scenario all --pods 100 --iterations 50

# High-scale anomaly detection benchmark
python -m benchmarks.harness.runner --scenario anomaly-detection --pods 1000 --iterations 100

# Feature extraction benchmark
python -m benchmarks.harness.runner --scenario feature-extraction --pods 500 --iterations 100

# Database transaction benchmark
python -m benchmarks.harness.runner --scenario database --pods 100

# Fleet sync ingestion benchmark
python -m benchmarks.harness.runner --scenario fleet-sync --iterations 50

# Verify benchmark harness unit tests
python -m pytest benchmarks/tests/test_benchmark_harness.py -v
```

### Interpreting Output JSON (`benchmarks/results/benchmark_results_<timestamp>.json`)
Each run records:
- `schema_version`: `"1.0"`
- `benchmark_run_id`: Unique `run-<hex>` identifier
- `requests_total` / `requests_success`
- `throughput_per_second`
- `latency_ms`: `p50`, `p90`, `p95`, `p99`, `max`
- `peak_rss_mb`: Peak resident memory footprint in MiB
- `limitations`: Explicit disclosure when executed in offline synthetic Mode A

---

## 4. Multi-Cluster Fleet Hub-and-Spoke Architecture

KubeGuard's fleet system ([`prediction-service/src/fleet/`](../../prediction-service/src/fleet/)) follows a **strictly decoupled Hub-and-Spoke** model (`FLEET_ENABLED=false` by default):

1. **Edge Cluster Agents (`FLEET_ROLE=agent`)**:
   - Monitor local cluster workloads autonomously using local Prometheus and local `RuleEngine`/`HealingEngine`.
   - Buffer telemetry and incident events locally in `LocalEventBuffer` (`buffer.py`, bounded by `FLEET_MAX_BUFFER_EVENTS=10000`) when the Hub is unreachable.
   - Periodically register (`POST /fleet/clusters/register`), send heartbeats (`POST /fleet/clusters/{cluster_id}/heartbeat`, default every `15s`), and push idempotent batches (`POST /fleet/clusters/{cluster_id}/sync`, default batch size `100`) with exponential backoff (`1.0s` to `60.0s`).
2. **Central Hub (`FLEET_ROLE=hub`)**:
   - Tracks cluster liveness (`ONLINE`, `DEGRADED`, `OFFLINE` after `FLEET_OFFLINE_TIMEOUT_SECONDS=60s`).
   - Aggregates fleet-wide incidents deduplicated by `(cluster_id, local_incident_id)`.
   - Coordinates desired model versions and declarative policy versions without holding `cluster-admin` or remote `kubectl` execution privileges on edge clusters.

---

## 5. Fleet Model Distribution Strategies & State Machine

Managed by `ModelRolloutManager` in [`prediction-service/src/fleet/model_distribution.py`](../../prediction-service/src/fleet/model_distribution.py):

### Supported Rollout Strategies (`ModelRolloutStrategy`)
- `SINGLE_CLUSTER`: Targets one explicit cluster for isolated validation.
- `CANARY`: Deploys to a subset first before wider expansion.
- `PROGRESSIVE`: Stages rollout across cluster waves controlled by `rollout_percentage` (`1`–`100`).
- `ALL_CLUSTERS`: Distributes desired model version across all targeted/registered clusters.

### Rollout & Per-Cluster States
- **Rollout Lifecycle (`ModelRolloutStatus`)**: `CREATED` → `VALIDATING` → `CANARY` → `ROLLING_OUT` → `COMPLETED` (with pause/resume/cancel/rollback transitions: `PAUSED`, `CANCELLED`, `FAILED`, `ROLLED_BACK`).
- **Cluster Model State (`ClusterModelStatus`)**: `AVAILABLE` → `DISTRIBUTING` → `RECEIVED` → `VALIDATED` → `SHADOW` / `CANARY` → `ACTIVE` (or `REJECTED`, `FAILED`, `ROLLED_BACK`, `SUPERSEDED`, `PENDING_OFFLINE`, `DRIFT`).
- **Approval Gate**: `auto_approve` defaults to `false` (`approval_status = "PENDING"`), requiring explicit operator approval (`POST /fleet/rollouts/{rollout_id}/approve` or `kubeguard fleet rollout-approve`).

---

## 6. Fleet Declarative Policy Governance & Reconciliation

### Policy Versioning & Validation (`PolicyGovernanceManager`)
Managed in [`prediction-service/src/fleet/policy_governance.py`](../../prediction-service/src/fleet/policy_governance.py):
- Policies require `schema_version: 1` and receive a canonical SHA-256 checksum (`json.dumps(policy_dict, sort_keys=True)`).
- Policy statuses follow `DRAFT` → `VALIDATED` → `APPROVED` → `CANARY` → `ACTIVE` (or `REJECTED`, `ROLLED_BACK`, `SUPERSEDED`).
- Safety checks validate `healing.cooldown >= 0`, `healing.maxActionsPerHour >= 0`, and restrict `healing.allowedActions` to `{"restart", "rollout_restart", "evict", "webhook"}`.

### Drift Detection & Reconciliation (`FleetReconciler`)
Implemented in [`prediction-service/src/fleet/reconciliation.py`](../../prediction-service/src/fleet/reconciliation.py):
1. Identifies offline clusters (`now - last_seen > offline_timeout_seconds` or `status == "OFFLINE"`).
2. Marks pending rollouts on offline clusters as `PENDING_OFFLINE` until heartbeats resume.
3. For online clusters:
   - If `actual_version != desired_version` (excluding terminal `REJECTED`/`FAILED`/`ROLLED_BACK` states), marks the cluster state as `DRIFT` (models) or `POLICY_DRIFT` (policies) and increments `kubeguard_fleet_drift_total`.
   - When `actual_version == desired_version`, transitions `DISTRIBUTING`/`RECEIVED`/`VALIDATED`/`DRIFT` states to `ACTIVE`.
4. Records every governance transition in `fleet_governance_audit`.

---

## 7. Fleet CLI Operations Playbook

Using the `kubeguard fleet` command group from [`cli/kubeguard_cli/commands/fleet.py`](../../cli/kubeguard_cli/commands/fleet.py):

```bash
# 1. Inspect registered clusters and aggregated fleet health
kubeguard fleet clusters
kubeguard fleet health
kubeguard fleet incidents

# 2. Inspect model distribution status and create a canary rollout
kubeguard fleet models
kubeguard fleet rollout-create --model-version 3 --strategy CANARY --clusters prod-east-1
kubeguard fleet rollout-approve <rollout-id>

# 3. Roll back a cluster's model version if needed
kubeguard fleet rollout-rollback --cluster prod-east-1 --version 2

# 4. Validate and manage declarative fleet policies
kubeguard fleet policy-list
kubeguard fleet policy-validate ./policy.json
kubeguard fleet policy-rollback --policy fleet-healing-policy --cluster prod-east-1 --version 1
```
