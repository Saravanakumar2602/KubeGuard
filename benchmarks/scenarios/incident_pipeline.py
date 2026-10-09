"""Incident Processing Pipeline Benchmark Scenario."""

from __future__ import annotations

import os
import sys
import time
import tempfile
from typing import Dict, Any
from benchmarks.harness.measurements import PerformanceMeasurementEngine
from benchmarks.harness.schema import BenchmarkResult
from benchmarks.generators.incident_generator import SyntheticIncidentGenerator

current_dir = os.path.dirname(os.path.abspath(__file__))
prediction_src = os.path.abspath(os.path.join(current_dir, "../../prediction-service/src"))
if prediction_src not in sys.path:
    sys.path.append(prediction_src)

from incident import Incident, Signal
from incident_store import IncidentStore


def run_incident_pipeline_benchmark(
    incident_count: int = 100,
) -> BenchmarkResult:
    """Benchmark end-to-end incident creation, persistence, query hydration, and healing audit logging."""
    generator = SyntheticIncidentGenerator(seed=42)
    measurement = PerformanceMeasurementEngine(
        scenario_name="incident_pipeline",
        parameters={"incident_count": incident_count, "cluster_mode": "offline"},
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = os.path.join(tmp_dir, "incident_bench.db")
        store = IncidentStore(db_path=db_path)

        synthetic_incidents = generator.generate_incidents(count=incident_count)

        measurement.start()

        for inc_data in synthetic_incidents:
            start_time = time.time()
            try:
                # 1. Instantiate Incident domain object
                inc = Incident(
                    incident_id=inc_data["incident_id"],
                    namespace=inc_data["namespace"],
                    pod=inc_data["pod"],
                    risk_level=inc_data["risk_level"],
                    risk_score=inc_data["risk_score"],
                    recommendation=inc_data["recommendation"],
                    signals=[
                        Signal(
                            signal_name=s["signal_name"],
                            severity=s["severity"],
                            value=s["value"],
                            description=s["description"],
                        )
                        for s in inc_data["signals"]
                    ],
                )

                # 2. Persist incident to IncidentStore
                store.create_incident(inc)

                # 3. Simulate Dry-Run Healing Audit Logging
                store.record_healing_attempt({
                    "attempt_id": f"att-{inc.incident_id}",
                    "incident_id": inc.incident_id,
                    "namespace": inc.namespace,
                    "pod": inc.pod,
                    "action": "restart",
                    "reason": "Synthetic benchmark dry-run healing",
                    "requested_at": time.time(),
                    "status": "dry_run_success",
                    "dry_run": True,
                })

                # 4. Read back incident & verify hydration
                hydrated = store.get_incident(inc.incident_id)
                if hydrated is None:
                    raise ValueError(f"Failed to hydrate incident {inc.incident_id}")

                elapsed_ms = (time.time() - start_time) * 1000.0
                measurement.record_observation(latency_ms=elapsed_ms, success=True)

            except Exception as e:
                elapsed_ms = (time.time() - start_time) * 1000.0
                measurement.record_observation(latency_ms=elapsed_ms, success=False)

    result = measurement.stop()
    result.limitations.append("Incident pipeline benchmark executed with safety defaults (dryRun=true, healing disabled).")
    return result
