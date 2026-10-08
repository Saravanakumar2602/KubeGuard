"""Unit and integration tests for Centralized Model Registry and Distributed ML Lifecycle (Phase 25)."""

import os
import sys
import io
import time
import tempfile
import pytest
import joblib
from sklearn.ensemble import IsolationForest

current_dir = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.abspath(os.path.join(current_dir, "../src"))
if src_dir not in sys.path:
    sys.path.append(src_dir)

from storage.sqlite_backend import SQLiteBackend
from storage.migrations import MigrationManager
from storage.artifact_store import LocalArtifactStore, DatabaseBlobStore, compute_checksum
from model_registry import ModelRegistry, ModelState, CURRENT_FEATURE_SCHEMA_VERSION, ModelVersionRecord
from model_store import ModelStore


def _fit_dummy_model():
    clf = IsolationForest(contamination=0.05, random_state=42)
    X = [[0.1 * i] * 11 for i in range(10)]
    clf.fit(X)
    return clf


@pytest.fixture
def temp_db_backend():
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = os.path.join(tmp_dir, "test_registry.db")
        backend = SQLiteBackend(db_path=db_path)
        MigrationManager(backend).initialize_schema()
        yield backend


@pytest.fixture
def temp_registry(temp_db_backend):
    artifact_store = DatabaseBlobStore(temp_db_backend)
    registry = ModelRegistry(temp_db_backend, artifact_store)
    yield registry, artifact_store, temp_db_backend


class TestModelRegistry:
    def test_model_registration_and_metadata(self, temp_registry):
        registry, artifact_store, backend = temp_registry
        clf = _fit_dummy_model()

        buf = io.BytesIO()
        joblib.dump({"model": clf, "metadata": {"model_version": 1}}, buf)
        raw_bytes = buf.getvalue()

        meta = {
            "trained_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "training_sample_count": 10,
            "model_source": "historical",
            "feature_schema_version": CURRENT_FEATURE_SCHEMA_VERSION,
        }

        record = registry.register_model(
            version=1,
            metadata=meta,
            artifact_bytes=raw_bytes,
            status=ModelState.ACTIVE.value,
        )

        assert record is not None
        assert record.model_version == 1
        assert record.status == ModelState.ACTIVE.value
        assert record.training_sample_count == 10
        assert record.feature_schema_version == CURRENT_FEATURE_SCHEMA_VERSION
        assert record.artifact_checksum == compute_checksum(raw_bytes)

    def test_active_model_promotion_and_supersede(self, temp_registry):
        registry, artifact_store, backend = temp_registry
        clf = _fit_dummy_model()

        # Register v1 as ACTIVE
        buf1 = io.BytesIO()
        joblib.dump({"model": clf, "metadata": {"model_version": 1}}, buf1)
        raw_bytes1 = buf1.getvalue()
        registry.register_model(1, {"training_sample_count": 10}, raw_bytes1, status=ModelState.ACTIVE.value)

        active = registry.get_active_model()
        assert active is not None
        assert active.model_version == 1

        # Register v2 as VALIDATED then promote to ACTIVE
        buf2 = io.BytesIO()
        joblib.dump({"model": clf, "metadata": {"model_version": 2}}, buf2)
        raw_bytes2 = buf2.getvalue()
        registry.register_model(2, {"training_sample_count": 20}, raw_bytes2, status=ModelState.VALIDATED.value)

        success = registry.promote_model(2, promoted_by="test_user")
        assert success is True

        active_new = registry.get_active_model()
        assert active_new is not None
        assert active_new.model_version == 2

        v1_record = registry.get_model(1)
        assert v1_record.status == ModelState.SUPERSEDED.value

    def test_corrupted_artifact_rejection(self, temp_registry):
        registry, artifact_store, backend = temp_registry
        clf = _fit_dummy_model()

        buf = io.BytesIO()
        joblib.dump({"model": clf, "metadata": {"model_version": 1}}, buf)
        raw_bytes = buf.getvalue()

        registry.register_model(1, {"training_sample_count": 10}, raw_bytes, status=ModelState.VALIDATED.value)

        # Corrupt the artifact blob directly in database
        backend.execute("UPDATE model_artifacts SET artifact_data = ? WHERE model_version = 1", (b"corrupted bytes",))

        # Attempt to promote corrupted model v1
        success = registry.promote_model(1)
        assert success is False

        v1_record = registry.get_model(1)
        assert v1_record.status == ModelState.FAILED.value

    def test_feature_schema_mismatch_rejection(self, temp_registry):
        registry, artifact_store, backend = temp_registry
        clf = _fit_dummy_model()

        buf = io.BytesIO()
        joblib.dump({"model": clf, "metadata": {"model_version": 1}}, buf)
        raw_bytes = buf.getvalue()

        meta = {
            "training_sample_count": 10,
            "feature_schema_version": "v999_incompatible",
        }

        registry.register_model(1, meta, raw_bytes, status=ModelState.VALIDATED.value)

        success = registry.promote_model(1)
        assert success is False
        assert registry.get_active_model() is None

    def test_model_rollback(self, temp_registry):
        registry, artifact_store, backend = temp_registry
        clf = _fit_dummy_model()

        # Register v1, v2, v3
        for v in [1, 2, 3]:
            buf = io.BytesIO()
            joblib.dump({"model": clf, "metadata": {"model_version": v, "feature_schema_version": CURRENT_FEATURE_SCHEMA_VERSION}}, buf)
            registry.register_model(v, {"training_sample_count": v * 10, "feature_schema_version": CURRENT_FEATURE_SCHEMA_VERSION}, buf.getvalue(), status=ModelState.ACTIVE.value)

        assert registry.get_active_model().model_version == 3

        # Rollback to previous version (v2)
        rolled_ver = registry.rollback_model(operator="admin_test")
        assert rolled_ver == 2
        assert registry.get_active_model().model_version == 2

        v3_rec = registry.get_model(3)
        assert v3_rec.status == ModelState.ROLLED_BACK.value

        # Rollback explicitly to v1
        explicit_ver = registry.rollback_model(target_version=1, operator="admin_test")
        assert explicit_ver == 1
        assert registry.get_active_model().model_version == 1

    def test_multi_replica_sync_simulation(self, temp_db_backend):
        # Create two replica model stores pointing to the same shared backend DB
        store_replica1 = ModelStore(backend=temp_db_backend)
        store_replica2 = ModelStore(backend=temp_db_backend)

        clf = _fit_dummy_model()
        store_replica1.save_model(clf, training_sample_count=15, model_source="historical", model_version=1)

        # Verify replica 2 discovers and loads the active model version 1
        assert store_replica2.exists() is True
        loaded_clf, meta = store_replica2.load_model()
        assert loaded_clf is not None
        assert meta["model_version"] == 1
        assert meta["training_sample_count"] == 15
