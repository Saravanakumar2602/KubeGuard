"""Feature extraction performance benchmark scenario."""

from __future__ import annotations

import time
import sys
import os

# Resolve prediction-service src path
current_dir = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.abspath(os.path.join(current_dir, "../../prediction-service/src"))
if src_dir not in sys.path:
    sys.path.append(src_dir)

feature_src = os.path.abspath(os.path.join(current_dir, "../../feature-service/src"))
if feature_src not in sys.path:
    sys.path.append(feature_src)

from feature_service import FeatureService, PodFeatures
from benchmarks.generators.metrics_generator import SyntheticMetricsGenerator
from benchmarks.harness.measurements import PerformanceMeasurementEngine
from benchmarks.harness.schema import BenchmarkResult


def run_feature_extraction_benchmark(
    pod_count: int = 100,
    history_length: int = 60,
    iterations: int = 50,
) -> BenchmarkResult:
    """Execute feature extraction benchmark for specified pod count and history length."""
    generator = SyntheticMetricsGenerator(pod_count=pod_count, history_length=history_length)
    dataset = generator.generate_all_workload_features()

    engine = PerformanceMeasurementEngine(
        scenario_name="feature_extraction",
        parameters={"pod_count": pod_count, "history_length": history_length, "iterations": iterations},
    )

    engine.start()
    for _ in range(iterations):
        t0 = time.perf_counter()
        processed_count = 0
        for item in dataset:
            metrics_history = item["history"]
            if metrics_history:
                latest = metrics_history[-1]
                cpus = [m["cpu_usage"] for m in metrics_history]
                mems = [m["memory_bytes"] for m in metrics_history]

                # Compute feature vector
                feat = PodFeatures(
                    pod_name=item["pod"],
                    namespace=item["namespace"],
                    cpu_current=latest["cpu_usage"],
                    cpu_average=sum(cpus) / len(cpus),
                    cpu_max=max(cpus),
                    cpu_min=min(cpus),
                    cpu_trend=(cpus[-1] - cpus[0]) / max(len(cpus), 1),
                    memory_current=latest["memory_bytes"],
                    memory_average=sum(mems) / len(mems),
                    memory_max=max(mems),
                    memory_min=min(mems),
                    memory_trend=(mems[-1] - mems[0]) / max(len(mems), 1),
                    restart_count=latest["restart_count"],
                )
                processed_count += 1

        t1 = time.perf_counter()
        elapsed_ms = (t1 - t0) * 1000.0
        engine.record_observation(elapsed_ms, success=True)

    return engine.stop()
