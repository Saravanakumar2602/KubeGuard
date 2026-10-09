# KubeGuard AI — Performance Benchmarking Suite (Phase 33)

This directory contains the reproducible benchmark harness, synthetic workload generators, and performance test scenarios for KubeGuard AI.

## Directory Structure

```text
benchmarks/
├── README.md                   # Benchmark user guide and architecture overview
├── config/
│   ├── baseline.yaml           # Baseline benchmark workload configuration
│   └── stress.yaml             # High-concurrency stress test configuration
├── generators/
│   ├── metrics_generator.py    # Pod CPU, memory, and restart metrics generator
│   ├── incident_generator.py   # Synthetic incident and signal generator
│   └── fleet_event_generator.py # Multi-cluster fleet telemetry generator
├── scenarios/
│   ├── feature_extraction.py   # CPU/memory trend calculation benchmarks
│   ├── anomaly_detection.py    # Isolation Forest ML inference benchmarks
│   ├── database.py             # SQLite/PostgreSQL transactional write/read benchmarks
│   ├── api_latency.py          # FastAPI HTTP endpoint latency & throughput benchmarks
│   ├── fleet_sync.py           # Fleet Hub agent sync ingestion benchmarks
│   ├── prometheus_queries.py   # PromQL query parsing & mapping benchmarks
│   ├── incident_pipeline.py    # End-to-end incident store & audit logging benchmarks
│   └── mixed_load.py           # Combined end-to-end workload benchmarks
├── harness/
│   ├── runner.py               # CLI runner entrypoint
│   ├── schema.py               # Versioned JSON Result Schema v1.0
│   ├── measurements.py         # Timing, percentiles (p50, p90, p95, p99), & RSS memory tracker
│   └── environment.py          # OS, CPU, Memory, and backend metadata collector
├── results/
│   └── .gitkeep                # JSON output directory
└── tests/
    └── test_benchmark_harness.py # Unit tests for benchmark harness and scenarios
```

## Quick Start Commands

Run all offline benchmark scenarios for 100 pods:
```bash
python -m benchmarks.harness.runner --scenario all --pods 100 --iterations 50
```

Run specific benchmark scenarios:
```bash
# Feature Extraction
python -m benchmarks.harness.runner --scenario feature-extraction --pods 500 --iterations 100

# Isolation Forest ML Anomaly Detection
python -m benchmarks.harness.runner --scenario anomaly-detection --pods 1000 --iterations 100

# Database Transactions
python -m benchmarks.harness.runner --scenario database --pods 100

# Fleet Synchronization
python -m benchmarks.harness.runner --scenario fleet-sync --iterations 50
```

Run Harness Unit Tests:
```bash
pytest benchmarks/tests/test_benchmark_harness.py
```

## Result Schema & Analysis

Results are automatically saved to `benchmarks/results/benchmark_results_<timestamp>.json` following Schema v1.0:

```json
{
  "schema_version": "1.0",
  "benchmark_run_id": "run-a1b2c3d4e5f6",
  "timestamp_utc": "2026-10-09T15:00:00Z",
  "scenario": "feature_extraction",
  "environment": {
    "os": "Windows",
    "python_version": "3.10.11",
    "cpu_count": 8,
    "database_backend": "sqlite",
    "cluster_mode": "offline"
  },
  "parameters": {
    "pod_count": 100,
    "iterations": 50
  },
  "requests_total": 50,
  "requests_success": 50,
  "throughput_per_second": 1420.5,
  "latency_ms": {
    "p50": 0.65,
    "p90": 0.88,
    "p95": 1.12,
    "p99": 1.45,
    "max": 1.82
  },
  "peak_rss_mb": 42.5,
  "limitations": [
    "Executed in Mode A (Offline mode using synthetic metric history)."
  ]
}
```

## Benchmark Modes

- **Mode A (Offline)**: Development machine synthetic workload testing (no live cluster required).
- **Mode B (Integration)**: Isolated cluster integration benchmarking (requires live Kubernetes, Prometheus, and PostgreSQL).
