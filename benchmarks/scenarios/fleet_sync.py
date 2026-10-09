"""Fleet agent/hub multi-cluster event synchronization benchmark scenario."""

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
from fleet.cluster_registry import ClusterRegistry
from fleet.synchronization import FleetSyncEngine
from benchmarks.generators.fleet_event_generator import SyntheticFleetEventGenerator
from benchmarks.harness.measurements import PerformanceMeasurementEngine
from benchmarks.harness.schema import BenchmarkResult


def run_fleet_sync_benchmark(
    cluster_count: int = 10,
    events_per_batch: int = 100,
) -> BenchmarkResult:
    """Benchmark multi-cluster fleet heartbeat and telemetry batch ingestion latency."""
    tmp_dir = tempfile.mkdtemp()
    db_path = os.path.join(tmp_dir, "fleet_bench.db")

    backend = SQLiteBackend(db_path=db_path)
    MigrationManager(backend).initialize_schema()
    registry = ClusterRegistry(backend=backend)
    sync_engine = FleetSyncEngine(backend=backend)

    generator = SyntheticFleetEventGenerator(cluster_count=cluster_count, events_per_batch=events_per_batch)
    clusters = generator.generate_clusters()

    # Pre-register clusters
    for c in clusters:
        registry.register_cluster(
            cluster_id=c["cluster_id"],
            cluster_name=c["cluster_name"],
            region=c["region"],
            environment=c["environment"],
        )

    engine = PerformanceMeasurementEngine(
        scenario_name="fleet_sync",
        parameters={"cluster_count": cluster_count, "events_per_batch": events_per_batch},
    )

    engine.start()
    for c in clusters:
        payload = generator.generate_sync_batch(c["cluster_id"])
        t0 = time.perf_counter()
        res = sync_engine.process_sync_batch(payload)
        t1 = time.perf_counter()
        engine.record_observation((t1 - t0) * 1000.0, success=res.get("accepted", False))

    result = engine.stop()
    backend.close()
    try:
        if os.path.exists(db_path):
            os.remove(db_path)
    except Exception:
        pass

    return result
