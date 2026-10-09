"""Sustained Load & Stability Benchmark Scenario (Stage 5)."""

from __future__ import annotations

import time
import sys
import os
from typing import Dict, Any
from fastapi.testclient import TestClient

current_dir = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.abspath(os.path.join(current_dir, "../../prediction-service/src"))
if src_dir not in sys.path:
    sys.path.append(src_dir)

from api import app
from benchmarks.harness.measurements import PerformanceMeasurementEngine
from benchmarks.harness.schema import BenchmarkResult


def run_sustained_load_benchmark(
    duration_seconds: int = 30,
    concurrency: int = 5,
) -> BenchmarkResult:
    """Execute sustained-load test against FastAPI endpoints over a fixed duration window."""
    client = TestClient(app)
    engine = PerformanceMeasurementEngine(
        scenario_name="sustained_load",
        parameters={"duration_seconds": duration_seconds, "concurrency": concurrency},
    )

    engine.start()
    end_by = time.time() + duration_seconds
    endpoints = ["/health", "/ready", "/diagnostics"]

    idx = 0
    while time.time() < end_by:
        target = endpoints[idx % len(endpoints)]
        idx += 1
        t0 = time.perf_counter()
        try:
            resp = client.get(target)
            t1 = time.perf_counter()
            elapsed_ms = (t1 - t0) * 1000.0
            engine.record_observation(elapsed_ms, success=(resp.status_code == 200))
        except Exception:
            t1 = time.perf_counter()
            elapsed_ms = (t1 - t0) * 1000.0
            engine.record_observation(elapsed_ms, success=False)

    result = engine.stop()
    result.limitations.append(f"Sustained load test executed in Mode A for {duration_seconds} seconds duration.")
    return result
