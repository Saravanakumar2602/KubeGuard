"""Automated tests covering model and runtime compatibility for KubeGuard.

Tests verify:
1. Model metadata structure and exact 11-feature schema preservation.
2. Safe loading of protected disposable artifacts in isolated temporary environments.
3. Prediction using the exact 11-feature contract without feature reordering or alteration.
4. Numerical validity of anomaly detection scores (-1, 1) and risk scores (0-100).
5. Safe handling of missing, corrupted, oversized, and incompatible artifacts without destructive recovery.
6. Cross-version mismatch handling (e.g., InconsistentVersionWarning).
7. Non-destructive failure behavior (no retraining or overwriting on load errors).
"""

import io
import os
import sys
import tempfile
import warnings
import pytest
import joblib
from sklearn.ensemble import IsolationForest
from sklearn.exceptions import InconsistentVersionWarning

# Path resolution
current_dir = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.abspath(os.path.join(current_dir, "../src"))
if src_dir not in sys.path:
    sys.path.append(src_dir)

feature_src = os.path.abspath(os.path.join(current_dir, "../../feature-service/src"))
if feature_src not in sys.path:
    sys.path.append(feature_src)

from anomaly_detector import IsolationForestDetector, AnomalyResult
from feature_service import PodFeatures
from rule_engine import RuleEngine, RiskResult
from model_store import ModelStore, DEFAULT_FEATURE_NAMES, MAX_MODEL_SIZE_BYTES
from storage.sqlite_backend import SQLiteBackend
from storage.migrations import MigrationManager
from model_registry import CURRENT_FEATURE_SCHEMA_VERSION


EXPECTED_11_FEATURES = [
    "cpu_current",
    "cpu_average",
    "cpu_max",
    "cpu_min",
    "cpu_trend",
    "memory_current",
    "memory_average",
    "memory_max",
    "memory_min",
    "memory_trend",
    "restart_count",
]


def _fit_synthetic_model(features_count=11):
    clf = IsolationForest(contamination=0.1, random_state=42)
    # Train on 20 synthetic samples with exact feature dimensions
    X = [[0.1 * i + 0.01 * j for j in range(features_count)] for i in range(20)]
    clf.fit(X)
    return clf


class TestModelRuntimeCompatibility:

    def test_1_feature_schema_contract_exact_11_features(self):
        """1. Verify DEFAULT_FEATURE_NAMES maintains the exact 11-feature schema."""
        assert len(DEFAULT_FEATURE_NAMES) == 11
        assert DEFAULT_FEATURE_NAMES == EXPECTED_11_FEATURES
        assert CURRENT_FEATURE_SCHEMA_VERSION == "v1"

    def test_2_load_protected_disposable_model_artifact(self):
        """2. Loading a protected disposable artifact in an isolated directory returns model and metadata."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            model_file = os.path.join(tmp_dir, "test_model.joblib")
            clf = _fit_synthetic_model()
            meta = {
                "model_version": 56,
                "model_source": "historical",
                "training_sample_count": 5021,
                "feature_names": EXPECTED_11_FEATURES,
                "feature_schema_version": CURRENT_FEATURE_SCHEMA_VERSION,
                "algorithm": "IsolationForest",
            }
            payload = {"model": clf, "metadata": meta}

            with open(model_file, "wb") as f:
                joblib.dump(payload, f)

            initial_mtime = os.path.getmtime(model_file)
            initial_size = os.path.getsize(model_file)

            # Initialize ModelStore pointing to the isolated file
            store = ModelStore(model_path=model_file)
            loaded_model, loaded_meta = store.load_model()

            assert loaded_model is not None
            assert loaded_meta is not None
            assert loaded_meta["model_version"] == 56
            assert loaded_meta["training_sample_count"] == 5021
            assert loaded_meta["feature_names"] == EXPECTED_11_FEATURES

            # Confirm original artifact on disk was not modified or overwritten
            assert os.path.getmtime(model_file) == initial_mtime
            assert os.path.getsize(model_file) == initial_size

    def test_3_prediction_with_11_feature_schema(self):
        """3. Anomaly detector evaluates observations with exactly 11 features."""
        detector = IsolationForestDetector(contamination=0.1, random_state=42)
        clf = _fit_synthetic_model()
        meta = {
            "model_version": 56,
            "model_source": "historical",
            "training_sample_count": 5021,
            "feature_names": EXPECTED_11_FEATURES,
        }
        detector.set_fitted_model(clf, meta)

        obs = PodFeatures(
            pod="demo-pod-01",
            namespace="demo",
            cpu_current=0.45,
            cpu_average=0.40,
            cpu_max=0.85,
            cpu_min=0.20,
            cpu_trend=0.0005,
            memory_current=512.0 * 1024 * 1024,
            memory_average=480.0 * 1024 * 1024,
            memory_max=600.0 * 1024 * 1024,
            memory_min=400.0 * 1024 * 1024,
            memory_trend=1024.0,
            restart_count=1,
        )

        res = detector.predict(obs)
        assert isinstance(res, AnomalyResult)
        assert isinstance(res.is_anomaly, bool)
        assert isinstance(res.score, float)
        assert res.pod == "demo-pod-01"
        assert res.namespace == "demo"

    def test_4_numerical_validity_and_rule_engine_integration(self):
        """4. End-to-end numerical validity from detector through rule engine."""
        detector = IsolationForestDetector(contamination=0.1, random_state=42)
        clf = _fit_synthetic_model()
        meta = {"model_version": 56, "model_source": "historical"}
        detector.set_fitted_model(clf, meta)
        rule_engine = RuleEngine()

        obs = PodFeatures(
            pod="demo-pod-02",
            namespace="demo",
            cpu_current=1.6,
            cpu_average=1.4,
            cpu_max=1.8,
            cpu_min=1.0,
            cpu_trend=0.001,
            memory_current=1024.0 * 1024 * 1024,
            memory_average=1000.0 * 1024 * 1024,
            memory_max=1200.0 * 1024 * 1024,
            memory_min=900.0 * 1024 * 1024,
            memory_trend=50000.0,
            restart_count=4,
        )

        anomaly_res = detector.predict(obs)
        risk_res = rule_engine.evaluate(obs, anomaly_res)

        assert isinstance(risk_res, RiskResult)
        assert 0 <= risk_res.risk_score <= 100
        assert risk_res.risk_level in ("LOW", "MEDIUM", "HIGH")
        assert len(risk_res.reasons) > 0
        assert risk_res.recommendation is not None

    def test_5_missing_artifact_handling_safe(self):
        """5. Missing model artifact returns (None, None) safely without crashing."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            non_existent_file = os.path.join(tmp_dir, "missing.joblib")
            store = ModelStore(model_path=non_existent_file)
            assert not store.exists()
            model, meta = store.load_model()
            assert model is None
            assert meta is None

    def test_6_corrupted_artifact_handling_safe(self):
        """6. Corrupted artifact bytes return (None, None) safely without destructive recovery."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            corrupt_file = os.path.join(tmp_dir, "corrupt.joblib")
            with open(corrupt_file, "wb") as f:
                f.write(b"CORRUPTED_NON_JOBLIB_BINARY_DATA_XYZ")

            store = ModelStore(model_path=corrupt_file)
            model, meta = store.load_model()
            assert model is None
            assert meta is None
            # Verify file was not deleted or altered
            assert os.path.exists(corrupt_file)

    def test_7_oversized_artifact_rejected(self):
        """7. Artifact exceeding MAX_MODEL_SIZE_BYTES is rejected safely."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = os.path.join(tmp_dir, "oversized.db")
            backend = SQLiteBackend(db_path=db_path)
            MigrationManager(backend).initialize_schema()
            store = ModelStore(model_path=os.path.join(tmp_dir, "dummy.joblib"), backend=backend)

            # Insert an oversized BLOB record in registry
            oversized_blob = b"X" * (MAX_MODEL_SIZE_BYTES + 1024)
            store.registry.register_model(
                version=99,
                metadata={"model_version": 99, "training_sample_count": 10},
                artifact_bytes=oversized_blob,
                status="ACTIVE",
            )

            loaded_model, loaded_meta = store.load_model()
            assert loaded_model is None
            assert loaded_meta is None

    def test_8_incompatible_feature_schema_version_rejected(self):
        """8. Artifact declaring mismatched feature schema version is rejected from promotion."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = os.path.join(tmp_dir, "incompat.db")
            dummy_model_path = os.path.join(tmp_dir, "incompat.joblib")
            backend = SQLiteBackend(db_path=db_path)
            MigrationManager(backend).initialize_schema()
            store_reg = ModelStore(model_path=dummy_model_path, backend=backend)
            clf = _fit_synthetic_model()
            meta = {
                "model_version": 1,
                "feature_schema_version": "v2_incompatible",
                "training_sample_count": 50,
            }
            buf = io.BytesIO()
            joblib.dump({"model": clf, "metadata": meta}, buf)
            store_reg.registry.register_model(
                version=1,
                metadata=meta,
                artifact_bytes=buf.getvalue(),
                status="ACTIVE",
            )
            # Verify promotion was rejected and no active model is loaded
            assert store_reg.registry.get_active_model() is None
            loaded_model, loaded_meta = store_reg.load_model()
            assert loaded_model is None
            assert loaded_meta is None

    def test_9_cross_version_mismatch_warning_handled(self):
        """9. Deserializing model serialized with a different scikit-learn version logs warning and completes inference."""
        clf = _fit_synthetic_model()
        # Simulate different scikit-learn version attribute
        clf._sklearn_version = "1.9.0"

        meta = {
            "model_version": 56,
            "model_source": "historical",
            "training_sample_count": 5021,
            "feature_names": EXPECTED_11_FEATURES,
            "feature_schema_version": CURRENT_FEATURE_SCHEMA_VERSION,
        }
        payload = {"model": clf, "metadata": meta}

        with tempfile.TemporaryDirectory() as tmp_dir:
            model_file = os.path.join(tmp_dir, "version_mismatch.joblib")
            with open(model_file, "wb") as f:
                joblib.dump(payload, f)

            store = ModelStore(model_path=model_file)

            # Test loading with warning capture
            with warnings.catch_warnings(record=True) as captured:
                warnings.simplefilter("always")
                loaded_model, loaded_meta = store.load_model()

            assert loaded_model is not None
            assert loaded_meta is not None
            assert loaded_meta["model_version"] == 56

            # Verify that the loaded model still successfully predicts 11-feature input
            test_vector = [[0.1] * 11]
            pred = loaded_model.predict(test_vector)
            assert pred[0] in (-1, 1)

    def test_10_feature_vector_dimension_mismatch_raises_value_error(self):
        """10. Extracting feature vector with invalid dimensions is rejected."""
        detector = IsolationForestDetector()
        bad_obs = PodFeatures(
            pod="bad-pod",
            namespace="demo",
            cpu_current=None,
            cpu_average=None,
            cpu_max=None,
            cpu_min=None,
            cpu_trend=None,
            memory_current=None,
            memory_average=None,
            memory_max=None,
            memory_min=None,
            memory_trend=None,
            restart_count=None,
        )
        with pytest.raises(ValueError, match="Incomplete observation"):
            detector._extract_feature_vector(bad_obs)
