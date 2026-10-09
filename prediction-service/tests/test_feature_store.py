"""Unit tests for SQLite FeatureStore."""

import os
import sys
import time
import tempfile
import pytest

current_dir = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.abspath(os.path.join(current_dir, "../src"))
if src_dir not in sys.path:
    sys.path.append(src_dir)

feature_src = os.path.abspath(os.path.join(current_dir, "../../feature-service/src"))
if feature_src not in sys.path:
    sys.path.append(feature_src)

from feature_store import FeatureStore
from feature_service import PodFeatures


import gc

@pytest.fixture
def temp_store():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        tmp_db = f.name
    store = FeatureStore(db_path=tmp_db)
    yield store
    del store
    gc.collect()
    if os.path.exists(tmp_db):
        try:
            os.remove(tmp_db)
        except OSError:
            pass



def _make_pod_features(pod="nginx-1", ns="demo", cpu=0.05, mem=50.0):
    return PodFeatures(
        pod=pod,
        namespace=ns,
        cpu_current=cpu,
        cpu_average=cpu,
        cpu_max=cpu * 1.2,
        cpu_min=cpu * 0.8,
        cpu_trend=0.0001,
        memory_current=mem * 1024 * 1024,
        memory_average=mem * 1024 * 1024,
        memory_max=mem * 1.1 * 1024 * 1024,
        memory_min=mem * 0.9 * 1024 * 1024,
        memory_trend=10.0,
        restart_count=0,
    )


class TestFeatureStore:
    def test_database_initialization(self, temp_store):
        assert os.path.exists(temp_store.db_path)

    def test_sqlite_pragmas_wal_and_busy_timeout(self, temp_store):
        with temp_store._connect() as conn:
            journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            busy_timeout = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
            foreign_keys = conn.execute("PRAGMA foreign_keys;").fetchone()[0]

            assert journal_mode.lower() == "wal"
            assert busy_timeout == 5000
            assert foreign_keys == 1
        assert temp_store.count_features() == 0

    def test_save_and_count_feature(self, temp_store):
        pf = _make_pod_features()
        saved = temp_store.save_feature(pf)
        assert saved is True
        assert temp_store.count_features() == 1

    def test_deduplication_in_5s_window(self, temp_store):
        pf = _make_pod_features()
        now = time.time()
        assert temp_store.save_feature(pf, timestamp=now) is True
        # Immediate second save for same pod/ns within 5s window should return False
        assert temp_store.save_feature(pf, timestamp=now + 1.0) is False
        assert temp_store.count_features() == 1

    def test_get_features(self, temp_store):
        pf1 = _make_pod_features(pod="p1", ns="demo")
        pf2 = _make_pod_features(pod="p2", ns="test")
        now = time.time()
        temp_store.save_feature(pf1, timestamp=now)
        temp_store.save_feature(pf2, timestamp=now + 10.0)

        feats = temp_store.get_features()
        assert len(feats) == 2
        assert feats[0].pod == "p1"
        assert feats[1].pod == "p2"

    def test_get_recent_features(self, temp_store):
        pf1 = _make_pod_features(pod="p1")
        pf2 = _make_pod_features(pod="p2")
        now = time.time()

        temp_store.save_feature(pf1, timestamp=now - 7200.0)  # 2h ago
        temp_store.save_feature(pf2, timestamp=now - 60.0)    # 1m ago

        recent = temp_store.get_recent_features(seconds=3600) # last 1h
        assert len(recent) == 1
        assert recent[0].pod == "p2"

    def test_retention_purge(self, temp_store):
        pf1 = _make_pod_features(pod="old")
        pf2 = _make_pod_features(pod="new")
        now = time.time()

        temp_store.save_feature(pf1, timestamp=now - 10 * 86400) # 10 days ago
        temp_store.save_feature(pf2, timestamp=now)               # today

        assert temp_store.count_features() == 2
        deleted = temp_store.delete_old_features(retention_days=7)
        assert deleted == 1
        assert temp_store.count_features() == 1

        remaining = temp_store.get_features()
        assert remaining[0].pod == "new"

    def test_rejects_incomplete_observations(self, temp_store):
        incomplete = PodFeatures(
            pod="broken",
            namespace="demo",
            cpu_current=None,
            cpu_average=0.1,
            cpu_max=0.1,
            cpu_min=0.1,
            cpu_trend=0.0,
            memory_current=None,
            memory_average=100.0,
            memory_max=100.0,
            memory_min=100.0,
            memory_trend=0.0,
            restart_count=0,
        )
        assert temp_store.save_feature(incomplete) is False
        assert temp_store.count_features() == 0

    def test_get_pod_feature_history_filters_by_namespace_and_pod(self, temp_store):
        now = time.time()
        pf_target = _make_pod_features(pod="mem-pod", ns="kubeguard-test")
        pf_target.memory_trend = 15000.0

        pf_other_pod = _make_pod_features(pod="other-pod", ns="kubeguard-test")
        pf_other_pod.memory_trend = 20000.0

        pf_other_ns = _make_pod_features(pod="mem-pod", ns="demo")
        pf_other_ns.memory_trend = 25000.0

        temp_store.save_feature(pf_target, timestamp=now - 300.0)
        temp_store.save_feature(pf_other_pod, timestamp=now - 200.0)
        temp_store.save_feature(pf_other_ns, timestamp=now - 100.0)

        history = temp_store.get_pod_feature_history("kubeguard-test", "mem-pod", seconds=3600.0)
        assert len(history) == 1
        assert history[0].pod == "mem-pod"
        assert history[0].namespace == "kubeguard-test"
        assert history[0].memory_trend == 15000.0

    def test_historical_memory_trend_rule_evaluation(self, temp_store):
        from rule_engine import RuleEngine
        engine = RuleEngine()

        now = time.time()
        pf_past = _make_pod_features(pod="mem-pod", ns="kubeguard-test")
        pf_past.memory_trend = 15000.0
        temp_store.save_feature(pf_past, timestamp=now - 600.0)

        # Current plateaued pod observation
        pf_current = _make_pod_features(pod="mem-pod", ns="kubeguard-test")
        pf_current.memory_trend = 5.0
        pf_current.restart_count = 55

        history = temp_store.get_pod_feature_history("kubeguard-test", "mem-pod", seconds=3600.0)
        res = engine.evaluate(pf_current, None, history=history)

        # Score: Restarts = 15 + min((55-20)/2, 15) = 30; Historical growth = 15; Total = 45 (MEDIUM)
        assert res.risk_score == 45
        assert res.risk_level == "MEDIUM"
        assert any("Recent memory growth detected" in r for r in res.reasons)
        assert "Monitor memory growth" in res.recommendation

    def test_historical_memory_trend_expiry_after_lookback(self, temp_store):
        from rule_engine import RuleEngine
        engine = RuleEngine(historical_memory_trend_lookback_seconds=1800.0)

        now = time.time()
        pf_old = _make_pod_features(pod="mem-pod", ns="kubeguard-test")
        pf_old.memory_trend = 15000.0
        # Observation older than 1800s lookback (2400s ago)
        temp_store.save_feature(pf_old, timestamp=now - 2400.0)

        pf_current = _make_pod_features(pod="mem-pod", ns="kubeguard-test")
        pf_current.memory_trend = 0.0
        pf_current.restart_count = 55

        history = temp_store.get_pod_feature_history("kubeguard-test", "mem-pod", seconds=1800.0)
        res = engine.evaluate(pf_current, None, history=history)

        # Historical penalty expired, score based only on restarts (30)
        assert res.risk_score == 30
        assert not any("Recent memory growth" in r for r in res.reasons)

    def test_historical_memory_trend_no_double_counting_with_current_growth(self, temp_store):
        from rule_engine import RuleEngine
        engine = RuleEngine()

        now = time.time()
        pf_past = _make_pod_features(pod="mem-pod", ns="kubeguard-test")
        pf_past.memory_trend = 15000.0
        temp_store.save_feature(pf_past, timestamp=now - 300.0)

        # Current memory trend is ALSO active (> 1000 threshold)
        pf_current = _make_pod_features(pod="mem-pod", ns="kubeguard-test")
        pf_current.memory_trend = 5000.0
        pf_current.restart_count = 0

        history = temp_store.get_pod_feature_history("kubeguard-test", "mem-pod", seconds=3600.0)
        res = engine.evaluate(pf_current, None, history=history)

        # Current memory growth awards 25 points; historical rule does NOT double count
        assert res.risk_score == 25
        assert any("Memory usage is increasing significantly" in r for r in res.reasons)
        assert not any("Recent memory growth" in r for r in res.reasons)

    def test_get_pod_feature_history_empty_or_none_trends(self, temp_store):
        from rule_engine import RuleEngine
        engine = RuleEngine()

        # 1. Non-existent pod history should return empty list
        history = temp_store.get_pod_feature_history("nonexistent-ns", "nonexistent-pod", seconds=3600.0)
        assert history == []

        # 2. History with None memory_trend handled safely by RuleEngine
        now = time.time()
        pf_none = _make_pod_features(pod="none-pod", ns="demo")
        pf_none.memory_trend = None
        temp_store.save_feature(pf_none, timestamp=now - 300.0)

        history_none = temp_store.get_pod_feature_history("demo", "none-pod", seconds=3600.0)
        assert len(history_none) == 1
        assert history_none[0].memory_trend is None

        pf_current = _make_pod_features(pod="none-pod", ns="demo")
        pf_current.memory_trend = 0.0
        res = engine.evaluate(pf_current, None, history=history_none)
        assert not any("Recent memory growth" in r for r in res.reasons)

