"""Isolation Forest anomaly detection predict performance benchmark scenario."""

from __future__ import annotations

import time
import sys
import os
import random

current_dir = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.abspath(os.path.join(current_dir, "../../prediction-service/src"))
if src_dir not in sys.path:
    sys.path.append(src_dir)

feature_src = os.path.abspath(os.path.join(current_dir, "../../feature-service/src"))
if feature_src not in sys.path:
    sys.path.append(feature_src)

from anomaly_detector import IsolationForestDetector
from feature_service import PodFeatures
from benchmarks.generators.metrics_generator import SyntheticMetricsGenerator
from benchmarks.harness.measurements import PerformanceMeasurementEngine
from benchmarks.harness.schema import BenchmarkResult


def run_anomaly_detection_benchmark(
    pod_count: int = 100,
    iterations: int = 50,
) -> BenchmarkResult:
    """Execute Isolation Forest prediction latency benchmark for a fleet of pods."""
    detector = IsolationForestDetector(contamination=0.1, random_state=42)

    # Train bootstrap model
    detector._train_bootstrap_model()

    generator = SyntheticMetricsGenerator(pod_count=pod_count)
    dataset = generator.generate_all_workload_features()

    engine = PerformanceMeasurementEngine(
        scenario_name="anomaly_detection",
        parameters={"pod_count": pod_count, "iterations": iterations},
    )

    # Prepare PodFeatures objects
    sample_features = []
    for item in dataset:
        latest = item["history"][-1]
        pf = PodFeatures(
            pod_name=item["pod"],
            namespace=item["namespace"],
            cpu_current=latest["cpu_usage"],
            cpu_average=latest["cpu_usage"],
            cpu_max=latest["cpu_usage"],
            cpu_min=latest["cpu_usage"],
            cpu_trend=0.0,
            memory_current=latest["memory_bytes"],
            memory_average=latest["memory_bytes"],
            memory_max=latest["memory_bytes"],
            memory_min=latest["memory_bytes"],
            memory_trend=0.0,
            restart_count=latest["restart_count"],
        )
        sample_features.append(pf)

    engine.start()
    for _ in range(iterations):
        t0 = time.perf_counter()
        for pf in sample_features:
            detector.predict(pf)
        t1 = time.perf_counter()
        elapsed_ms = (t1 - t0) * 1000.0
        engine.record_observation(elapsed_ms, success=True)

    return engine.stop()
