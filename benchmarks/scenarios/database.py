"""Database performance benchmark scenario for SQLite / PostgreSQL backends."""

from __future__ import annotations

import time
import sys
import os
import tempfile

current_dir = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.abspath(os.path.join(current_dir, "../../prediction-service/src"))
if src_dir not in sys.path:
    sys.path.append(src_dir)

from storage.sqlite_backend import SQLiteBackend
from storage.migrations import MigrationManager
from incident_store import IncidentStore
from benchmarks.generators.incident_generator import SyntheticIncidentGenerator
from benchmarks.harness.measurements import PerformanceMeasurementEngine
from benchmarks.harness.schema import BenchmarkResult


def run_database_benchmark(
    record_count: int = 500,
    backend_type: str = "sqlite",
) -> BenchmarkResult:
    """Benchmark transactional incident insertion and query performance."""
    tmp_dir = tempfile.mkdtemp()
    db_path = os.path.join(tmp_dir, "bench_test.db")

    backend = SQLiteBackend(db_path=db_path)
    MigrationManager(backend).initialize_schema()
    store = IncidentStore(backend=backend)

    generator = SyntheticIncidentGenerator(incident_count=record_count)
    incidents = generator.generate_incidents()

    engine = PerformanceMeasurementEngine(
        scenario_name="database_transactions",
        parameters={"record_count": record_count, "database_backend": backend_type},
    )

    engine.start()

    # 1. Benchmark Batch Writes
    for inc in incidents:
        t0 = time.perf_counter()
        store.record_incident(
            namespace=inc["namespace"],
            pod=inc["pod"],
            risk_level=inc["risk_level"],
            risk_score=inc["risk_score"],
            recommendation=inc["recommendation"],
            signals=inc["signals"],
        )
        t1 = time.perf_counter()
        engine.record_observation((t1 - t0) * 1000.0, success=True)

    # 2. Benchmark Queries
    t0 = time.perf_counter()
    _ = store.get_incidents(limit=100)
    t1 = time.perf_counter()
    engine.record_observation((t1 - t0) * 1000.0, success=True)

    result = engine.stop()
    backend.close()
    try:
        if os.path.exists(db_path):
            os.remove(db_path)
    except Exception:
        pass

    return result
