"""Mixed Load Performance Benchmark Scenario combining API, DB, Feature Extraction, and Fleet ingestion."""

from __future__ import annotations

import time
from typing import Dict, Any
from benchmarks.harness.measurements import PerformanceMeasurementEngine
from benchmarks.harness.schema import BenchmarkResult
from benchmarks.scenarios.feature_extraction import run_feature_extraction_benchmark
from benchmarks.scenarios.anomaly_detection import run_anomaly_detection_benchmark
from benchmarks.scenarios.database import run_database_benchmark
from benchmarks.scenarios.fleet_sync import run_fleet_sync_benchmark


def run_mixed_load_benchmark(
    iterations: int = 20,
) -> BenchmarkResult:
    """Execute concurrent mixed workload scenario combining extraction, ML inference, DB transactions, and fleet sync."""
    measurement = PerformanceMeasurementEngine(
        scenario_name="mixed_load",
        parameters={"iterations": iterations, "cluster_mode": "offline"},
    )

    measurement.start()

    for _ in range(iterations):
        start_time = time.time()
        try:
            # 1. Feature extraction
            run_feature_extraction_benchmark(pod_count=20, iterations=5)
            # 2. Anomaly prediction
            run_anomaly_detection_benchmark(pod_count=20, iterations=5)
            # 3. Database operations
            run_database_benchmark(record_count=50)
            # 4. Fleet sync event ingestion
            run_fleet_sync_benchmark(cluster_count=3, events_per_batch=20)

            elapsed_ms = (time.time() - start_time) * 1000.0
            measurement.record_observation(latency_ms=elapsed_ms, success=True)
        except Exception:
            elapsed_ms = (time.time() - start_time) * 1000.0
            measurement.record_observation(latency_ms=elapsed_ms, success=False)

    result = measurement.stop()
    result.limitations.append("Mixed load benchmark combines synthetic feature, ML, DB, and Fleet operations in sequence.")
    return result
