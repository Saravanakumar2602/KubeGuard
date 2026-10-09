"""Unit tests for KubeGuard benchmark generators, harness engine, and scenarios."""

import os
import sys
import pytest

current_dir = os.path.dirname(os.path.abspath(__file__))
benchmarks_dir = os.path.abspath(os.path.join(current_dir, "../.."))
if benchmarks_dir not in sys.path:
    sys.path.append(benchmarks_dir)

from benchmarks.generators.metrics_generator import SyntheticMetricsGenerator
from benchmarks.generators.incident_generator import SyntheticIncidentGenerator
from benchmarks.generators.fleet_event_generator import SyntheticFleetEventGenerator
from benchmarks.scenarios.feature_extraction import run_feature_extraction_benchmark
from benchmarks.scenarios.anomaly_detection import run_anomaly_detection_benchmark
from benchmarks.scenarios.database import run_database_benchmark
from benchmarks.scenarios.api_latency import run_api_latency_benchmark
from benchmarks.scenarios.fleet_sync import run_fleet_sync_benchmark
from benchmarks.scenarios.prometheus_queries import run_prometheus_queries_benchmark
from benchmarks.scenarios.incident_pipeline import run_incident_pipeline_benchmark
from benchmarks.scenarios.mixed_load import run_mixed_load_benchmark


def test_synthetic_metrics_generator():
    """Verify synthetic metrics generator produces expected pod count and structure."""
    gen = SyntheticMetricsGenerator(pod_count=10, history_length=20)
    dataset = gen.generate_all_workload_features()
    assert len(dataset) == 10
    assert len(dataset[0]["history"]) == 20
    assert "cpu_usage" in dataset[0]["history"][0]


def test_synthetic_incident_generator():
    """Verify synthetic incident generator outputs valid incident structures."""
    gen = SyntheticIncidentGenerator(incident_count=5)
    incidents = gen.generate_incidents()
    assert len(incidents) == 5
    assert incidents[0]["risk_level"] in ["LOW", "MEDIUM", "HIGH"]


def test_synthetic_fleet_event_generator():
    """Verify synthetic fleet event generator outputs sync payloads."""
    gen = SyntheticFleetEventGenerator(cluster_count=3, events_per_batch=10)
    payload = gen.generate_sync_batch("cluster-001")
    assert payload["cluster_id"] == "cluster-001"
    assert len(payload["events"]) == 10


def test_feature_extraction_scenario():
    """Verify feature extraction benchmark runs cleanly and returns valid result schema."""
    res = run_feature_extraction_benchmark(pod_count=10, history_length=10, iterations=5)
    assert res.scenario == "feature_extraction"
    assert res.requests_total == 5
    assert res.requests_success == 5
    assert res.throughput_per_second > 0.0


def test_anomaly_detection_scenario():
    """Verify anomaly detection benchmark runs cleanly."""
    res = run_anomaly_detection_benchmark(pod_count=10, iterations=5)
    assert res.scenario == "anomaly_detection"
    assert res.requests_total == 5
    assert res.requests_success == 5


def test_database_scenario():
    """Verify database transaction benchmark scenario."""
    res = run_database_benchmark(record_count=20, backend_type="sqlite")
    assert res.scenario == "database_transactions"
    assert res.requests_total == 21  # 20 writes + 1 query
    assert res.requests_success == 21


def test_api_latency_scenario():
    """Verify API latency benchmark scenario."""
    res = run_api_latency_benchmark(endpoint="/health", requests_total=10)
    assert res.scenario == "api_latency"
    assert res.requests_total == 10
    assert res.requests_success == 10


def test_fleet_sync_scenario():
    """Verify fleet synchronization benchmark scenario."""
    res = run_fleet_sync_benchmark(cluster_count=3, events_per_batch=10)
    assert res.scenario == "fleet_sync"
    assert res.requests_total == 3
    assert res.requests_success == 3


def test_prometheus_queries_scenario():
    """Verify prometheus queries scenario."""
    res = run_prometheus_queries_benchmark(pod_count=10, queries_total=5)
    assert res.scenario == "prometheus_queries"
    assert res.requests_total == 5
    assert res.requests_success == 5


def test_incident_pipeline_scenario():
    """Verify incident pipeline scenario."""
    res = run_incident_pipeline_benchmark(incident_count=5)
    assert res.scenario == "incident_pipeline"
    assert res.requests_total == 5
    assert res.requests_success == 5


def test_mixed_load_scenario():
    """Verify mixed load scenario."""
    res = run_mixed_load_benchmark(iterations=2)
    assert res.scenario == "mixed_load"
    assert res.requests_total == 2
    assert res.requests_success == 2

