"""Prometheus Query Latency & Throughput Benchmark Scenario."""

from __future__ import annotations

import time
from typing import Dict, Any, List
from benchmarks.harness.measurements import PerformanceMeasurementEngine
from benchmarks.harness.schema import BenchmarkResult
from benchmarks.generators.metrics_generator import SyntheticMetricGenerator


def run_prometheus_queries_benchmark(
    pod_count: int = 100,
    queries_total: int = 50,
) -> BenchmarkResult:
    """Benchmark simulated and offline PromQL metric query parsing and feature aggregation performance."""
    generator = SyntheticMetricGenerator(seed=42)
    measurement = PerformanceMeasurementEngine(
        scenario_name="prometheus_queries",
        parameters={"pod_count": pod_count, "queries_total": queries_total, "cluster_mode": "offline"},
    )

    measurement.start()

    # Pre-generate synthetic prometheus query responses
    synthetic_query_data = generator.generate_pod_metrics(pod_count=pod_count, history_length=60)

    for _ in range(queries_total):
        start_time = time.time()
        try:
            # Simulate client-side query result parsing and metric mapping
            parsed_series = []
            for pod in synthetic_query_data:
                parsed_series.append({
                    "pod_name": pod["pod_name"],
                    "namespace": pod["namespace"],
                    "cpu_usage_cores": pod["cpu_series"][-1],
                    "memory_usage_bytes": pod["memory_series"][-1],
                    "restart_count": pod["restart_count"],
                })
            
            elapsed_ms = (time.time() - start_time) * 1000.0
            measurement.record_observation(latency_ms=elapsed_ms, success=True)
        except Exception as e:
            elapsed_ms = (time.time() - start_time) * 1000.0
            measurement.record_observation(latency_ms=elapsed_ms, success=False)

    result = measurement.stop()
    result.limitations.append("Simulated offline PromQL response parsing without live Prometheus server network I/O.")
    return result
