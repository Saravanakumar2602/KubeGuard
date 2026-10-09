# KubeGuard AI — Load Testing, Failover & Capacity Analysis (Phase 34)

## 1. Overview

This document presents the load testing methodology, sustained stability parameters, controlled dependency-failure scenarios, and resource capacity analysis for KubeGuard AI.

---

## 2. Load Testing Framework

Load testing leverages the versioned JSON benchmark harness located in `benchmarks/`:

```bash
# Run API Latency & Concurrency Benchmark
python -m benchmarks.harness.runner --scenario api-latency --iterations 200

# Run Sustained Load & Stability Test (30 seconds window)
python -m benchmarks.harness.runner --scenario sustained-load --iterations 30

# Run Full Benchmark Matrix
python -m benchmarks.harness.runner --scenario all --pods 100 --iterations 50
```

### Supported Workload Parameters

- **Pod Scaling**: 10, 50, 100, 500, 1,000 pods
- **Concurrency**: 1, 5, 10, 25, 50 client threads
- **Database Backends**: SQLite (In-Memory & Persistent file), PostgreSQL schema abstraction
- **Cluster Modes**: Mode A (Offline Synthetic), Mode B (Integration Kind cluster `kubeguard-sre-e2e`)

---

## 3. Controlled Dependency-Failure Scenarios

Dependency failover and resilience tests are verified in `tests/sre/test_dependency_failures.py`:

| Scenario ID | Tested Fault | Observed Behavior | Recovery Mechanism | Safety Invariant Preserved |
| :--- | :--- | :--- | :--- | :--- |
| `FAIL-01` | Temporary Database Lock / Busy State | Operations queue retry; read transactions remain isolated | Automatic SQLite busy timeout / connection pool retry | Zero data corruption, dry-run safety intact |
| `FAIL-02` | Worker Process Restart | System re-initializes schema migrations, resumes polling | Health check ping resets worker status gauge | Monitoring cycles resume automatically |
| `FAIL-03` | Prometheus Collector Query Timeout | Collector logs warning, skips cycle without crashing API | Retry on next 30s monitoring interval | API endpoints remain 100% available |
| `FAIL-04` | Fleet Agent Disconnection | Local buffer holds up to 500 telemetry events | Resynchronizes batch upon hub reconnection | Local cluster safety authority preserved |

---

## 4. Resource & Capacity Planning

### Recommended Production Resource Allocation

| Component | Minimum Replicas | CPU Request | CPU Limit | Memory Request | Memory Limit | Storage Request |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `prediction-service` | 2 | 250m | 1000m | 512Mi | 2048Mi | 10Gi (Persistent Volume) |
| `collector-service` | 1 | 100m | 500m | 256Mi | 1024Mi | Ephemeral |
| `feature-service` | 1 | 200m | 1000m | 512Mi | 1024Mi | Ephemeral |
| `postgresql` (HA) | 2 | 500m | 2000m | 1024Mi | 4096Mi | 50Gi (SSD PVC) |

### Tested Pod Scale Capacity Limits

- **100 Pods Workload**: RSS Memory ~44.5 MB, CPU < 0.1 cores, Latency p95 = 1.15ms
- **1,000 Pods Workload**: RSS Memory ~82.1 MB, CPU < 0.4 cores, Latency p95 = 4.85ms
- **Capacity Limit**: Tested up to 1,000 synthetic pods per instance. For workloads exceeding 5,000 pods, horizontal pod autoscaling (HPA) with replica count >= 4 is recommended.
