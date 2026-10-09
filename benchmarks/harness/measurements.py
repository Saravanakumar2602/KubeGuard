"""Measurement and percentile computation engine for KubeGuard benchmarks."""

from __future__ import annotations

import time
import psutil
from typing import List, Dict, Any, Tuple
from benchmarks.harness.schema import LatencyPercentiles, BenchmarkResult, EnvironmentMetadata


class PerformanceMeasurementEngine:
    """Engine to record latency observations and compute percentiles, throughput, and memory RSS."""

    def __init__(self, scenario_name: str, parameters: Dict[str, Any] | None = None) -> None:
        self.scenario_name = scenario_name
        self.parameters = parameters or {}
        self.latencies_ms: List[float] = []
        self.success_count: int = 0
        self.failure_count: int = 0
        self.timeout_count: int = 0
        self.start_time: float = 0.0
        self.end_time: float = 0.0
        self.process = psutil.Process()
        self.initial_memory_mb: float = self._get_memory_mb()

    def _get_memory_mb(self) -> float:
        try:
            return float(self.process.memory_info().rss) / (1024 * 1024)
        except Exception:
            return 0.0

    def start(self) -> None:
        """Start recording benchmark execution time."""
        self.start_time = time.time()

    def record_observation(self, latency_ms: float, success: bool = True, timeout: bool = False) -> None:
        """Record a single operation timing observation."""
        self.latencies_ms.append(latency_ms)
        if timeout:
            self.timeout_count += 1
            self.failure_count += 1
        elif success:
            self.success_count += 1
        else:
            self.failure_count += 1

    def stop(self) -> BenchmarkResult:
        """Stop benchmark recording and compute result summary metrics."""
        self.end_time = time.time()
        duration = max(self.end_time - self.start_time, 0.0001)
        total_ops = len(self.latencies_ms)
        throughput = float(total_ops) / duration if total_ops > 0 else 0.0

        percentiles = LatencyPercentiles()
        if self.latencies_ms:
            sorted_lat = sorted(self.latencies_ms)
            n = len(sorted_lat)
            percentiles.p50 = round(sorted_lat[int(n * 0.50)], 3)
            percentiles.p90 = round(sorted_lat[int(n * 0.90)], 3) if n >= 10 else percentiles.p50
            percentiles.p95 = round(sorted_lat[int(n * 0.95)], 3) if n >= 20 else percentiles.p90
            percentiles.p99 = round(sorted_lat[int(n * 0.99)], 3) if n >= 100 else percentiles.p95
            percentiles.max = round(sorted_lat[-1], 3)

        peak_memory = self._get_memory_mb()

        return BenchmarkResult(
            scenario=self.scenario_name,
            environment=EnvironmentMetadata(
                database_backend=self.parameters.get("database_backend", "sqlite"),
                cluster_mode=self.parameters.get("cluster_mode", "offline"),
            ),
            parameters=self.parameters,
            requests_total=total_ops,
            requests_success=self.success_count,
            requests_failed=self.failure_count,
            timeouts=self.timeout_count,
            duration_seconds=round(duration, 3),
            throughput_per_second=round(throughput, 2),
            latency_ms=percentiles,
            peak_rss_mb=round(peak_memory, 2),
        )
