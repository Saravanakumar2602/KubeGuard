"""Unit and regression tests for FeatureService: namespace isolation, timestamp handling, and trend calculations."""

import pytest
from feature_service import FeatureService, MetricSample, PodMetricHistory, PodFeatures
from kubeguard_prometheus_client import PrometheusClient


class DummyClient(PrometheusClient):
    """Mock Prometheus client for offline testing."""
    def query(self, *args, **kwargs):
        return {"status": "success", "data": {"result": []}}

    def query_range(self, *args, **kwargs):
        return {"status": "success", "data": {"result": []}}


class TestFeatureServiceTrends:
    """Test suite verifying FeatureService trend calculation and timestamp handling."""

    @pytest.fixture
    def service(self) -> FeatureService:
        return FeatureService(prometheus_client=DummyClient())

    # 1. Chronologically ordered samples
    def test_chronologically_ordered_samples(self, service: FeatureService):
        samples = [
            MetricSample(timestamp=100.0, value=10.0),
            MetricSample(timestamp=200.0, value=20.0),
            MetricSample(timestamp=300.0, value=30.0),
        ]
        # Slope: (30 - 10) / (300 - 100) = 20 / 200 = 0.1 units/sec
        trend = service._calculate_trend(samples)
        assert trend is not None
        assert pytest.approx(trend, rel=1e-5) == 0.1

    # 2. Samples provided out of order
    def test_out_of_order_samples(self, service: FeatureService):
        unordered = [
            MetricSample(timestamp=300.0, value=30.0),
            MetricSample(timestamp=100.0, value=10.0),
            MetricSample(timestamp=200.0, value=20.0),
        ]
        trend = service._calculate_trend(unordered)
        assert trend is not None
        assert pytest.approx(trend, rel=1e-5) == 0.1

    # 3. Duplicate timestamps handled deterministically
    def test_duplicate_timestamps_deterministic(self, service: FeatureService):
        samples = [
            MetricSample(timestamp=100.0, value=10.0),
            MetricSample(timestamp=100.0, value=14.0),  # Duplicate timestamp at t=100 (avg = 12)
            MetricSample(timestamp=200.0, value=22.0),
        ]
        # At t=100 value is (10+14)/2 = 12. At t=200 value is 22. Slope = (22 - 12)/100 = 0.1
        trend = service._calculate_trend(samples)
        assert trend is not None
        assert pytest.approx(trend, rel=1e-5) == 0.1

    # 4. Empty history
    def test_empty_history_returns_none(self, service: FeatureService):
        assert service._calculate_trend([]) is None

    # 5. Single sample
    def test_single_sample_returns_zero(self, service: FeatureService):
        samples = [MetricSample(timestamp=100.0, value=50.0)]
        assert service._calculate_trend(samples) == 0.0

    # 6. Constant metric values
    def test_constant_metric_values_returns_zero(self, service: FeatureService):
        samples = [
            MetricSample(timestamp=100.0, value=50.0),
            MetricSample(timestamp=200.0, value=50.0),
            MetricSample(timestamp=300.0, value=50.0),
        ]
        assert service._calculate_trend(samples) == 0.0

    # 7. Increasing metric values
    def test_increasing_metric_values(self, service: FeatureService):
        samples = [
            MetricSample(timestamp=1000.0, value=100.0),
            MetricSample(timestamp=1010.0, value=150.0),
            MetricSample(timestamp=1020.0, value=200.0),
        ]
        trend = service._calculate_trend(samples)
        assert trend is not None
        assert pytest.approx(trend, rel=1e-5) == 5.0

    # 8. Decreasing metric values (recovery)
    def test_decreasing_metric_values(self, service: FeatureService):
        samples = [
            MetricSample(timestamp=1000.0, value=200.0),
            MetricSample(timestamp=1010.0, value=150.0),
            MetricSample(timestamp=1020.0, value=100.0),
        ]
        trend = service._calculate_trend(samples)
        assert trend is not None
        assert pytest.approx(trend, rel=1e-5) == -5.0


class TestFeatureServiceNamespaceIsolation:
    """Test suite verifying cross-namespace isolation and composite identity handling."""

    @pytest.fixture
    def service(self) -> FeatureService:
        return FeatureService(prometheus_client=DummyClient())

    # 9. Cross-namespace pod collisions
    def test_cross_namespace_pod_isolation(self, service: FeatureService):
        # Two namespaces (prod and dev) both have a pod named "nginx-pod"
        cpu_h_prod = PodMetricHistory(
            pod="nginx-pod",
            namespace="prod",
            metric="cpu",
            samples=[
                MetricSample(timestamp=100.0, value=1.5),
                MetricSample(timestamp=200.0, value=2.0),
            ],
        )
        cpu_h_dev = PodMetricHistory(
            pod="nginx-pod",
            namespace="dev",
            metric="cpu",
            samples=[
                MetricSample(timestamp=100.0, value=0.1),
                MetricSample(timestamp=200.0, value=0.1),
            ],
        )

        mem_h_prod = PodMetricHistory(
            pod="nginx-pod",
            namespace="prod",
            metric="memory",
            samples=[
                MetricSample(timestamp=100.0, value=1e9),
                MetricSample(timestamp=200.0, value=2e9),
            ],
        )
        mem_h_dev = PodMetricHistory(
            pod="nginx-pod",
            namespace="dev",
            metric="memory",
            samples=[
                MetricSample(timestamp=100.0, value=5e7),
                MetricSample(timestamp=200.0, value=5e7),
            ],
        )

        restarts = {
            ("prod", "nginx-pod"): 10,
            ("dev", "nginx-pod"): 0,
        }

        features = service.calculate_features(
            cpu_histories=[cpu_h_prod, cpu_h_dev],
            memory_histories=[mem_h_prod, mem_h_dev],
            restart_counts=restarts,
        )

        assert len(features) == 2

        prod_feat = next(f for f in features if f.namespace == "prod" and f.pod == "nginx-pod")
        dev_feat = next(f for f in features if f.namespace == "dev" and f.pod == "nginx-pod")

        # Prod pod values
        assert prod_feat.cpu_current == 2.0
        assert prod_feat.cpu_average == 1.75
        assert prod_feat.restart_count == 10
        assert prod_feat.memory_current == 2e9
        assert prod_feat.memory_trend is not None
        assert prod_feat.memory_trend > 0

        # Dev pod values (must NOT have been overwritten by prod)
        assert dev_feat.cpu_current == 0.1
        assert dev_feat.cpu_average == 0.1
        assert dev_feat.restart_count == 0
        assert dev_feat.memory_current == 5e7
        assert dev_feat.memory_trend == 0.0

    # 10. Distinct pods in same namespace
    def test_distinct_pods_same_namespace(self, service: FeatureService):
        cpu_h1 = PodMetricHistory(
            pod="pod-a",
            namespace="default",
            metric="cpu",
            samples=[MetricSample(timestamp=100.0, value=0.2)],
        )
        cpu_h2 = PodMetricHistory(
            pod="pod-b",
            namespace="default",
            metric="cpu",
            samples=[MetricSample(timestamp=100.0, value=0.8)],
        )

        features = service.calculate_features(
            cpu_histories=[cpu_h1, cpu_h2],
            memory_histories=[],
            restart_counts={"pod-a": 1, "pod-b": 3},
        )

        assert len(features) == 2
        f_a = next(f for f in features if f.pod == "pod-a")
        f_b = next(f for f in features if f.pod == "pod-b")

        assert f_a.cpu_current == 0.2
        assert f_a.restart_count == 1
        assert f_b.cpu_current == 0.8
        assert f_b.restart_count == 3

    # 11. Feature schema validation: exactly 11 features matching model v56
    def test_feature_schema_exact_11_features(self, service: FeatureService):
        cpu_h = PodMetricHistory(
            pod="schema-pod",
            namespace="demo",
            metric="cpu",
            samples=[
                MetricSample(timestamp=100.0, value=0.5),
                MetricSample(timestamp=200.0, value=0.6),
            ],
        )
        mem_h = PodMetricHistory(
            pod="schema-pod",
            namespace="demo",
            metric="memory",
            samples=[
                MetricSample(timestamp=100.0, value=1e8),
                MetricSample(timestamp=200.0, value=1.1e8),
            ],
        )

        features = service.calculate_features([cpu_h], [mem_h], {"schema-pod": 2})
        assert len(features) == 1
        f = features[0]

        # Extract numerical features in the exact order required by IsolationForestDetector
        assert f.restart_count is not None
        vector = [
            f.cpu_current,
            f.cpu_average,
            f.cpu_max,
            f.cpu_min,
            f.cpu_trend,
            f.memory_current,
            f.memory_average,
            f.memory_max,
            f.memory_min,
            f.memory_trend,
            float(f.restart_count),
        ]
        assert len(vector) == 11
        assert all(v is not None for v in vector)
