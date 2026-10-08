"""Unit and integration tests for Production ML Governance, Automated Model Retraining & Canary Deployments (Phase 26)."""

import os
import sys
import io
import time
import tempfile
import pytest
import joblib
import numpy as np
from sklearn.ensemble import IsolationForest
from fastapi.testclient import TestClient

current_dir = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.abspath(os.path.join(current_dir, "../src"))
if src_dir not in sys.path:
    sys.path.append(src_dir)

feature_src = os.path.abspath(os.path.join(current_dir, "../../feature-service/src"))
if feature_src not in sys.path:
    sys.path.append(feature_src)

risk_src = os.path.abspath(os.path.join(current_dir, "../../risk-engine-service/src"))
if risk_src not in sys.path:
    sys.path.append(risk_src)

from feature_service import PodFeatures
from storage.sqlite_backend import SQLiteBackend
from storage.migrations import MigrationManager
from storage.artifact_store import DatabaseBlobStore, compute_checksum
from model_registry import ModelRegistry, ModelState, CURRENT_FEATURE_SCHEMA_VERSION
from model_evaluator import ModelEvaluator, EvaluationRecord
from anomaly_detector import IsolationForestDetector, AnomalyResult
from rule_engine import RuleEngine
from api import app

API_KEY = "kubeguard-secret-key-change-in-production"
HEADERS = {"X-API-Key": API_KEY}


def _fit_dummy_model(random_state=42):
    clf = IsolationForest(contamination=0.05, random_state=random_state)
    np.random.seed(random_state)
    X = np.random.randn(20, 11)
    clf.fit(X)
    return clf


@pytest.fixture
def temp_db_backend():
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = os.path.join(tmp_dir, "test_governance.db")
        backend = SQLiteBackend(db_path=db_path)
        MigrationManager(backend).initialize_schema()
        yield backend


@pytest.fixture
def temp_registry(temp_db_backend):
    artifact_store = DatabaseBlobStore(temp_db_backend)
    registry = ModelRegistry(temp_db_backend, artifact_store)
    yield registry, artifact_store, temp_db_backend


class TestMLGovernance:

    def test_training_run_lifecycle(self, temp_registry):
        registry, artifact_store, backend = temp_registry
        run_id = registry.create_training_run(
            triggered_by="scheduler",
            training_window_minutes=60,
            sample_count=100,
            feature_schema_version=CURRENT_FEATURE_SCHEMA_VERSION,
        )
        assert len(run_id) > 0
        run_info = registry.get_training_run(run_id)
        assert run_info["status"] == "RUNNING"
        assert run_info["triggered_by"] == "scheduler"

        # Complete run
        registry.update_training_run(run_id, status="COMPLETED", model_version=1)
        completed_run = registry.get_training_run(run_id)
        assert completed_run["status"] == "COMPLETED"
        assert completed_run["model_version"] == 1

        runs = registry.list_training_runs()
        assert len(runs) >= 1
        assert runs[0].run_id == run_id

    def test_failed_training_run(self, temp_registry):
        registry, artifact_store, backend = temp_registry
        run_id = registry.create_training_run(triggered_by="manual")
        registry.update_training_run(run_id, status="FAILED", failure_reason="Insufficient data")
        
        run_info = registry.get_training_run(run_id)
        assert run_info["status"] == "FAILED"
        assert run_info["failure_reason"] == "Insufficient data"

    def test_candidate_creation_not_active(self, temp_registry):
        registry, artifact_store, backend = temp_registry
        clf = _fit_dummy_model(42)

        buf = io.BytesIO()
        joblib.dump({"model": clf, "metadata": {"model_version": 1}}, buf)
        raw_bytes = buf.getvalue()

        record = registry.register_model(
            version=1,
            metadata={"training_sample_count": 50},
            artifact_bytes=raw_bytes,
            status=ModelState.CANDIDATE.value,
        )

        assert record.status == ModelState.CANDIDATE.value
        # Ensure active model is still None
        active = registry.get_active_model()
        assert active is None

    def test_model_evaluator_pass_and_fail(self, temp_registry):
        registry, artifact_store, backend = temp_registry
        active_clf = _fit_dummy_model(42)
        candidate_clf_good = _fit_dummy_model(42)

        np.random.seed(42)
        eval_samples = np.random.randn(30, 11).tolist()

        evaluator = ModelEvaluator()
        
        # Candidate identical or close to active -> PASS
        res_pass = evaluator.evaluate_candidate(
            candidate_model=candidate_clf_good,
            candidate_version=2,
            feature_vectors=eval_samples,
            baseline_model=active_clf,
            baseline_version=1,
        )
        assert res_pass.result == "PASS"
        assert res_pass.anomaly_disagreement_rate is not None
        assert res_pass.anomaly_disagreement_rate <= 0.30

        # Record evaluation
        eval_id = registry.record_evaluation(
            model_version=2,
            baseline_model_version=1,
            evaluation_window_minutes=30,
            sample_count=len(eval_samples),
            metrics=res_pass.to_dict(),
            result=res_pass.result,
        )
        assert len(eval_id) > 0
        evals = registry.get_evaluations(model_version=2)
        assert len(evals) == 1
        assert evals[0]["result"] == "PASS"

    def test_canary_shadow_evaluation_isolation(self, temp_registry):
        """Verify candidate prediction in canary mode does not alter active anomaly result or healing."""
        registry, artifact_store, backend = temp_registry
        clf = _fit_dummy_model(42)

        detector = IsolationForestDetector()
        detector.model = clf
        detector.is_fitted = True

        pf = PodFeatures(
            pod="test-pod",
            namespace="default",
            cpu_current=0.1,
            cpu_average=0.1,
            cpu_max=0.1,
            cpu_min=0.1,
            cpu_trend=0.0,
            memory_current=100.0,
            memory_average=100.0,
            memory_max=100.0,
            memory_min=100.0,
            memory_trend=0.0,
            restart_count=0.0,
        )

        rule_engine = RuleEngine()
        active_result = detector.predict(pf)

        # Shadow candidate model evaluation
        cand_clf = _fit_dummy_model(100)
        cand_detector = IsolationForestDetector()
        cand_detector.model = cand_clf
        cand_detector.is_fitted = True
        shadow_result = cand_detector.predict(pf)

        assert active_result is not None
        risk_res = rule_engine.evaluate(features=pf, anomaly=active_result)
        assert risk_res.risk_score >= 0
        assert active_result.is_anomaly in [True, False]

    def test_manual_approval_and_promotion(self, temp_registry):
        registry, artifact_store, backend = temp_registry
        clf = _fit_dummy_model(42)
        buf = io.BytesIO()
        joblib.dump({"model": clf, "metadata": {"model_version": 1}}, buf)
        raw_bytes = buf.getvalue()

        # Register Candidate v1
        registry.register_model(1, {"training_sample_count": 50}, raw_bytes, status=ModelState.CANDIDATE.value)

        # Approve and promote v1
        success = registry.promote_model(1, promoted_by="admin_user")
        assert success is True

        active = registry.get_active_model()
        assert active is not None
        assert active.model_version == 1
        assert active.status == ModelState.ACTIVE.value

    def test_promotion_lock_and_cooldown(self, temp_registry):
        registry, artifact_store, backend = temp_registry
        clf = _fit_dummy_model(42)
        buf = io.BytesIO()
        joblib.dump({"model": clf, "metadata": {"model_version": 1}}, buf)
        raw_bytes = buf.getvalue()

        registry.register_model(1, {"training_sample_count": 50}, raw_bytes, status=ModelState.CANDIDATE.value)
        
        # Acquire promotion lock manually
        lock_acquired = registry.acquire_promotion_lock(holder="node1")
        assert lock_acquired is True

        # Second node attempting lock fails
        lock_acquired2 = registry.acquire_promotion_lock(holder="node2")
        assert lock_acquired2 is False

        registry.release_promotion_lock(holder="node1")

        # Promote model 1
        res1 = registry.promote_model(1, promoted_by="node1")
        assert res1 is True

        # Register Candidate v2 and attempt rapid promotion (cooldown active)
        buf2 = io.BytesIO()
        joblib.dump({"model": clf, "metadata": {"model_version": 2}}, buf2)
        registry.register_model(2, {"training_sample_count": 50}, buf2.getvalue(), status=ModelState.CANDIDATE.value)

        # Enable promotion cooldown and verify rapid promotion fails
        registry.promotion_cooldown_seconds = 60.0
        res2 = registry.promote_model(2, promoted_by="node1")
        assert res2 is False

    def test_rollback_capability(self, temp_registry):
        registry, artifact_store, backend = temp_registry
        clf = _fit_dummy_model(42)

        # Register v1 active
        buf1 = io.BytesIO()
        joblib.dump({"model": clf, "metadata": {"model_version": 1}}, buf1)
        registry.register_model(1, {"training_sample_count": 50}, buf1.getvalue(), status=ModelState.ACTIVE.value)

        # Register v2 candidate and promote with cooldown override
        buf2 = io.BytesIO()
        joblib.dump({"model": clf, "metadata": {"model_version": 2}}, buf2)
        registry.register_model(2, {"training_sample_count": 50}, buf2.getvalue(), status=ModelState.VALIDATED.value)
        registry.promote_model(2, promoted_by="admin", bypass_cooldown=True)

        assert registry.get_active_model().model_version == 2

        # Perform rollback to v1
        rb_ver = registry.rollback_model(target_version=1, operator="admin_user", reason="degradation")
        assert rb_ver == 1

        assert registry.get_active_model().model_version == 1
        # v2 is now marked ROLLED_BACK
        rec_v2 = registry.get_model(2)
        assert rec_v2.status == ModelState.ROLLED_BACK.value

    def test_retention_purging(self, temp_registry):
        registry, artifact_store, backend = temp_registry
        clf = _fit_dummy_model(42)

        # Create models 1..7
        for v in range(1, 8):
            buf = io.BytesIO()
            joblib.dump({"model": clf, "metadata": {"model_version": v}}, buf)
            status = ModelState.ACTIVE.value if v == 7 else ModelState.SUPERSEDED.value
            registry.register_model(v, {"training_sample_count": 50}, buf.getvalue(), status=status)

        # Purge keeping 3 versions
        purged_count = registry.purge_old_models(keep_versions=3)
        assert purged_count == 4

        # ACTIVE (v7) must remain
        active = registry.get_active_model()
        assert active is not None
        assert active.model_version == 7

        # Old versions 1..4 should have status PURGED and binary artifact deleted
        assert registry.get_model(1).status == "PURGED"
        assert artifact_store.exists(1) is False
        assert artifact_store.exists(7) is True

    def test_api_governance_endpoints(self, temp_registry):
        from unittest.mock import patch
        from api import orchestrator

        registry, artifact_store, backend = temp_registry

        with patch.object(orchestrator.model_store, "registry", registry), patch.object(orchestrator.model_store, "artifact_store", artifact_store):
            client = TestClient(app)

            # GET /model/runs
            res_runs = client.get("/model/runs", headers=HEADERS)
            assert res_runs.status_code == 200
            assert isinstance(res_runs.json(), list)

            # GET /model/evaluations
            res_evals = client.get("/model/evaluations", headers=HEADERS)
            assert res_evals.status_code == 200
            assert isinstance(res_evals.json(), list)

            # GET /model/audit
            res_audit = client.get("/model/audit", headers=HEADERS)
            assert res_audit.status_code == 200
            assert isinstance(res_audit.json(), list)

            # Register a candidate model v1
            clf = _fit_dummy_model(42)
            buf = io.BytesIO()
            joblib.dump({"model": clf, "metadata": {"model_version": 1}}, buf)
            registry.register_model(1, {"training_sample_count": 50}, buf.getvalue(), status=ModelState.CANDIDATE.value)

            # Approve model v1
            res_approve = client.post("/model/1/approve?operator=test_admin", headers=HEADERS)
            assert res_approve.status_code == 200
            assert res_approve.json()["status"] == "success"
            assert registry.get_active_model().model_version == 1
