"""API read & write concurrency performance benchmark scenario."""

from __future__ import annotations

import time
import sys
import os
from fastapi.testclient import TestClient

current_dir = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.abspath(os.path.join(current_dir, "../../prediction-service/src"))
if src_dir not in sys.path:
    sys.path.append(src_dir)

from api import app
from benchmarks.harness.measurements import PerformanceMeasurementEngine
from benchmarks.harness.schema import BenchmarkResult


def run_api_latency_benchmark(
    endpoint: str = "/health",
    requests_total: int = 200,
) -> BenchmarkResult:
    """Benchmark FastAPI endpoint latency and throughput using FastAPI TestClient."""
    client = TestClient(app)

    engine = PerformanceMeasurementEngine(
        scenario_name="api_latency",
        parameters={"endpoint": endpoint, "requests_total": requests_total},
    )

    engine.start()
    for _ in range(requests_total):
        t0 = time.perf_counter()
        resp = client.get(endpoint)
        t1 = time.perf_counter()
        elapsed_ms = (t1 - t0) * 1000.0
        engine.record_observation(elapsed_ms, success=(resp.status_code == 200))

    return engine.stop()
