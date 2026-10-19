"""Unit and regression tests for RuleEngine prediction quality and risk scoring."""

import pytest
from feature_service import PodFeatures
from anomaly_detector import AnomalyResult
from rule_engine import RuleEngine, RiskResult


def _make_features(
    pod: str = "test-pod",
    namespace: str = "demo",
    cpu_current: float | None = 0.1,
    cpu_average: float | None = 0.1,
    cpu_max: float | None = 0.15,
    cpu_min: float | None = 0.05,
    cpu_trend: float | None = 0.0,
    memory_current: float | None = 50 * 1024 * 1024.0,  # 50 MB
    memory_average: float | None = 50 * 1024 * 1024.0,
    memory_max: float | None = 52 * 1024 * 1024.0,
    memory_min: float | None = 48 * 1024 * 1024.0,
    memory_trend: float | None = 0.0,
    restart_count: int = 0,
) -> PodFeatures:
    return PodFeatures(
        pod=pod,
        namespace=namespace,
        cpu_current=cpu_current,
        cpu_average=cpu_average,
        cpu_max=cpu_max,
        cpu_min=cpu_min,
        cpu_trend=cpu_trend,
        memory_current=memory_current,
        memory_average=memory_average,
        memory_max=memory_max,
        memory_min=memory_min,
        memory_trend=memory_trend,
        restart_count=restart_count,
    )


class TestRuleEngineScoring:
    """Test suite verifying RuleEngine risk evaluation across diverse workload conditions."""

    @pytest.fixture
    def engine(self) -> RuleEngine:
        return RuleEngine()

    # 1. Normal baseline workload
    def test_normal_baseline_workload(self, engine: RuleEngine):
        pf = _make_features(
            cpu_current=0.1,
            cpu_average=0.1,
            cpu_trend=0.0,
            memory_current=50 * 1024 * 1024.0,
            memory_trend=0.0,
            restart_count=0,
        )
        anomaly = AnomalyResult(pod="test-pod", namespace="demo", is_anomaly=False, score=0.1)
        res = engine.evaluate(pf, anomaly)

        assert res.risk_level == "LOW"
        assert res.risk_score == 0
        assert len(res.reasons) == 0
        assert "All monitored signals are currently within normal ranges." in res.recommendation

    # 2. Increasing CPU usage
    def test_increasing_cpu_usage(self, engine: RuleEngine):
        pf = _make_features(
            cpu_current=0.6,
            cpu_average=0.4,
            cpu_trend=0.002,  # > 0.0001 threshold
            memory_trend=0.0,
            restart_count=0,
        )
        anomaly = AnomalyResult(pod="test-pod", namespace="demo", is_anomaly=False, score=0.0)
        res = engine.evaluate(pf, anomaly)

        assert res.risk_score >= 20
        assert any("CPU usage is increasing significantly" in r for r in res.reasons)
        assert "Monitor CPU usage" in res.recommendation

    # 3. Sustained high CPU usage with flat trend
    def test_sustained_high_cpu_flat_trend(self, engine: RuleEngine):
        # 1.0 core sustained, flat trend (trend = 0.0)
        pf = _make_features(
            cpu_current=1.0,
            cpu_average=0.98,
            cpu_trend=0.0,  # Flat plateau
            memory_trend=0.0,
            restart_count=0,
        )
        anomaly = AnomalyResult(pod="test-pod", namespace="demo", is_anomaly=False, score=-0.1)
        res = engine.evaluate(pf, anomaly)

        # Must NOT be 0 risk score; sustained CPU pressure must be detected
        assert res.risk_score >= 15
        assert any("Sustained high CPU usage" in r or "Critical CPU" in r for r in res.reasons)
        assert "CPU" in res.recommendation

    # 4. Critical CPU pressure
    def test_critical_cpu_pressure(self, engine: RuleEngine):
        # 2.0 cores sustained or critical usage
        pf = _make_features(
            cpu_current=2.2,
            cpu_average=2.0,
            cpu_trend=0.00001,  # Below trend threshold but extremely high cores
            memory_trend=0.0,
            restart_count=0,
        )
        anomaly = AnomalyResult(pod="test-pod", namespace="demo", is_anomaly=False, score=-0.2)
        res = engine.evaluate(pf, anomaly)

        assert res.risk_score >= 20
        assert any("Critical CPU" in r or "Sustained high CPU" in r for r in res.reasons)

    # 5. CPU recovery
    def test_cpu_recovery(self, engine: RuleEngine):
        # CPU dropped significantly, negative trend
        pf = _make_features(
            cpu_current=0.3,
            cpu_average=0.7,
            cpu_trend=-0.005,  # Strong negative slope
            memory_trend=0.0,
            restart_count=0,
        )
        anomaly = AnomalyResult(pod="test-pod", namespace="demo", is_anomaly=False, score=0.1)
        res = engine.evaluate(pf, anomaly)

        # Negative slope should not trigger increasing CPU warning
        assert not any("CPU usage is increasing significantly" in r for r in res.reasons)
        assert any("recovering toward baseline" in r for r in res.reasons)

    # 6. Stable memory usage (high but non-growing)
    def test_stable_memory_usage(self, engine: RuleEngine):
        # 2 GB memory usage, but flat trend (0 bytes/sec)
        pf = _make_features(
            cpu_current=0.1,
            cpu_trend=0.0,
            memory_current=2 * 1024 * 1024 * 1024.0,  # 2 GB
            memory_average=2 * 1024 * 1024 * 1024.0,
            memory_trend=0.0,  # Stable
            restart_count=0,
        )
        res = engine.evaluate(pf, None)

        assert not any("Memory usage is increasing significantly" in r for r in res.reasons)
        assert res.risk_score == 0
        assert res.risk_level == "LOW"

    # 7. Increasing memory usage (memory leak / active growth)
    def test_increasing_memory_usage(self, engine: RuleEngine):
        pf = _make_features(
            memory_trend=5000.0,  # > 1000 threshold
            restart_count=0,
        )
        res = engine.evaluate(pf, None)

        assert res.risk_score == 25
        assert any("Memory usage is increasing significantly" in r for r in res.reasons)
        assert "Monitor memory growth" in res.recommendation

    # 8. Zero restarts
    def test_zero_restarts(self, engine: RuleEngine):
        pf = _make_features(restart_count=0)
        res = engine.evaluate(pf, None)
        assert res.risk_score == 0
        assert not any("restart" in r.lower() for r in res.reasons)

    # 9. Low restart counts (warning tier: 1-3 restarts)
    def test_low_restart_counts(self, engine: RuleEngine):
        pf = _make_features(restart_count=2)
        res = engine.evaluate(pf, None)
        assert res.risk_score == 5
        assert any("Pod has restarted (restarts: 2)" in r for r in res.reasons)
        assert res.risk_level == "LOW"

    # 10. Repeated and high restart counts
    def test_repeated_and_high_restart_counts(self, engine: RuleEngine):
        # Repeated restarts (critical threshold = 4)
        pf_rep = _make_features(restart_count=5)
        res_rep = engine.evaluate(pf_rep, None)
        assert res_rep.risk_score == 15
        assert any("Pod has restarted multiple times (restarts: 5)" in r for r in res_rep.reasons)

        # High restart frequency / storm
        pf_high = _make_features(restart_count=24)
        res_high = engine.evaluate(pf_high, None)
        # 15 + min((24-20)/2, 15) = 17
        assert res_high.risk_score >= 17
        assert any("High restart count detected" in r or "multiple times" in r for r in res_high.reasons)

    # 11. Missing metrics
    def test_missing_metrics_handled_safely(self, engine: RuleEngine):
        pf = _make_features(
            cpu_current=None,
            cpu_average=None,
            cpu_trend=None,
            memory_current=None,
            memory_average=None,
            memory_trend=None,
            restart_count=0,
        )
        res = engine.evaluate(pf, None)
        assert any("Insufficient metric data" in r for r in res.reasons)
        assert "All monitored signals are currently within normal ranges" not in res.recommendation
        assert "Verify Prometheus metric collection" in res.recommendation

    # 12. Insufficient historical data vs zero trend
    def test_insufficient_historical_data_vs_zero_trend(self, engine: RuleEngine):
        # None trend (no historical data) vs 0.0 trend (confirmed flat)
        pf_none_trend = _make_features(memory_trend=None)
        res_none = engine.evaluate(pf_none_trend, None)
        assert not any("increasing significantly" in r for r in res_none.reasons)

        pf_zero_trend = _make_features(memory_trend=0.0)
        res_zero = engine.evaluate(pf_zero_trend, None)
        assert not any("increasing significantly" in r for r in res_zero.reasons)

    # 13. Combinations of CPU, memory, restarts, and ML anomaly
    def test_combined_high_risk_incident(self, engine: RuleEngine):
        pf = _make_features(
            cpu_current=1.8,
            cpu_average=1.7,
            cpu_trend=0.003,
            memory_trend=8000.0,
            restart_count=6,
        )
        anomaly = AnomalyResult(pod="test-pod", namespace="demo", is_anomaly=True, score=-0.45)
        res = engine.evaluate(pf, anomaly)

        # ML anomaly (40) + Memory trend (25) + CPU (20+) + Restarts (15) >= 95
        assert res.risk_level == "HIGH"
        assert res.risk_score >= 90
        assert any("Unusual resource behavior" in r for r in res.reasons)
        assert any("Memory usage is increasing" in r for r in res.reasons)
        assert any("restarted multiple times" in r for r in res.reasons)
        assert "Investigate the workload for sustained memory growth" in res.recommendation
