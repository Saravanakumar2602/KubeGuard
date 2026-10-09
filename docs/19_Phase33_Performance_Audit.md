# KubeGuard Phase 33 Performance Audit & Benchmark Baseline

## Executive Summary
This document establishes the audit baseline, environmental context, and performance hypotheses for **KubeGuard Phase 33 — Performance & Scalability Benchmarking**. The objective is to construct a reproducible benchmarking suite, profile bottlenecks across prediction, feature calculation, database transactions, API throughput, and fleet synchronization, and apply evidence-based optimizations while maintaining strict safety invariants.

---

## 1. Initial Test Baseline

- **Audit Date**: 2026-10-09
- **Python Version**: Python 3.10.11
- **Operating System**: Windows (Win32)
- **Baseline Test Suite**: 252 tests passed, 0 failures in 57.34s
- **Security & Safety Defaults Preserved**:
  - `healing.enabled = false`
  - `healing.dryRun = true`
  - `fleet.enabled = false`
  - `rollout.autoPromotion = false`

---

## 2. Benchmark Architecture & Modes

KubeGuard supports two distinct benchmark modes:

1. **Mode A — Offline Benchmarks**:
   - Executes locally on synthetic workload data and mock dependencies.
   - Measures raw CPU/RAM latency of feature extraction, model prediction, database storage operations, and fleet event aggregation across pod scales (10 to 1,000 pods).
2. **Mode B — Integration Benchmarks**:
   - Executes against isolated live/kind cluster dependencies with real Prometheus endpoints and PostgreSQL instances when available.

---

## 3. Audited Performance Vectors & Hypotheses

| Performance Vector | Monitored Component | Hypothesized Bottleneck | Target Metric |
| :--- | :--- | :--- | :--- |
| **Feature Extraction** | `FeatureService` & `PodFeatures` | Iterative python loops over historical metrics vectors | Operations / sec & extraction latency (p95) |
| **Anomaly Detection** | `IsolationForestDetector` | Repeated fitting/prediction overhead across 1,000 pods | Predict latency per pod (p95 < 5ms) |
| **API Throughput** | FastAPI (`api.py`) | Synchronous DB queries in request thread pool | RPS & p95/p99 response latency |
| **Database Scaling** | `FeatureStore`, `IncidentStore` | High-frequency SQLite WAL lock contention / Postgres pool wait | Batch write transactions / sec |
| **Fleet Synchronization**| `FleetSyncEngine` & `LocalEventBuffer` | Inefficient buffer iteration during reconnection resync | Event drain rate (events / sec) |

---

## 4. Benchmark Package Structure

The benchmark suite is organized under `benchmarks/`:

```
benchmarks/
├── README.md                           # Documentation & execution instructions
├── config/                             # Benchmark configuration files
│   ├── baseline.yaml
│   └── stress.yaml
├── generators/                         # Synthetic workload generators
│   ├── metrics_generator.py            # Pod CPU/RAM/Restart metric generator (10-1000 pods)
│   ├── incident_generator.py           # Anomaly & incident scenario generator
│   └── fleet_event_generator.py        # Multi-cluster heartbeat & telemetry generator
├── scenarios/                          # Execution scenario benchmark runners
│   ├── feature_extraction.py           # Feature calculation latency benchmark
│   ├── anomaly_detection.py            # Isolation Forest predict benchmark
│   ├── database.py                     # SQLite / PostgreSQL transaction benchmark
│   ├── api_latency.py                  # API concurrency & throughput benchmark
│   └── fleet_sync.py                   # Fleet agent/hub synchronization benchmark
├── harness/                            # Benchmarking engine & schema
│   ├── runner.py                       # Main CLI benchmark execution runner
│   ├── measurements.py                 # Latency percentile & memory measurement engine
│   └── schema.py                       # Versioned JSON benchmark result schema v1.0
└── tests/                              # Benchmark harness unit tests
    └── test_benchmark_harness.py
```
