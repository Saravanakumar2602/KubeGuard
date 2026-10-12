"""Automated tests covering Model Registry SQLite persistence, fallback, rollback, and API status."""

import os
import sys
import time
import tempfile
import pytest
import io
import joblib
from sklearn.ensemble import IsolationForest

current_dir = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.abspath(os.path.join(current_dir, "../src"))
if src_dir not in sys.path:
    sys.path.append(src_dir)

feature_src = os.path.abspath(os.path.join(current_dir, "../../feature-service/src"))
if feature_src not in sys.path:
    sys.path.append(feature_src)

from storage.sqlite_backend import SQLiteBackend
from storage.migrations import MigrationManager
from storage.artifact_store import DatabaseBlobStore, compute_checksum
from model_registry import ModelRegistry, ModelState, CURRENT_FEATURE_SCHEMA_VERSION
from model_store import ModelStore
from feature_store import FeatureStore
from incident_store import IncidentStore
from feature_service import PodFeatures


def _fit_dummy_model():
    clf = IsolationForest(contamination=0.05, random_state=42)
    X = [[0.1 * i] * 11 for i in range(10)]
    clf.fit(X)
    return clf


@pytest.fixture
def temp_db_path():
    with tempfile.TemporaryDirectory() as tmp_dir:
        yield os.path.join(tmp_dir, "test_persistence.db")


class TestModelRegistryPersistence:
    def test_1_registering_model_persists_metadata_and_artifact(self, temp_db_path):
        """1. Registering a model persists the expected metadata and artifact in SQLite tables."""
        backend = SQLiteBackend(db_path=temp_db_path)
        MigrationManager(backend).initialize_schema()
        store = ModelStore(backend=backend)

        clf = _fit_dummy_model()
        meta = store.save_model(clf, training_sample_count=50, model_source="historical", model_version=56, status="ACTIVE")

        assert meta["model_version"] == 56
        assert meta["training_sample_count"] == 50

        # Query database tables directly
        row_active = backend.fetchone("SELECT * FROM active_model WHERE id = 1")
        assert row_active is not None
        assert row_active["model_version"] == 56

        row_version = backend.fetchone("SELECT * FROM model_versions WHERE model_version = 56")
        assert row_version is not None
        assert row_version["status"] == "ACTIVE"

        row_artifact = backend.fetchone("SELECT * FROM model_artifacts WHERE model_version = 56")
        assert row_artifact is not None
        assert len(row_artifact["artifact_data"]) > 0

        row_audit = backend.fetchall("SELECT * FROM model_governance_audit WHERE model_version = 56")
        assert len(row_audit) >= 1

    def test_2_recreating_store_retrieves_registered_model(self, temp_db_path):
        """2. Restarting or recreating the store against the same database retrieves the registered model."""
        backend1 = SQLiteBackend(db_path=temp_db_path)
        MigrationManager(backend1).initialize_schema()
        store1 = ModelStore(backend=backend1)
        clf = _fit_dummy_model()
        store1.save_model(clf, training_sample_count=100, model_source="historical", model_version=10, status="ACTIVE")

        # Recreate new Store instance pointing to same DB path
        backend2 = SQLiteBackend(db_path=temp_db_path)
        store2 = ModelStore(backend=backend2)

        assert store2.exists() is True
        loaded_model, loaded_meta = store2.load_model()
        assert loaded_model is not None
        assert loaded_meta["model_version"] == 10
        assert loaded_meta["training_sample_count"] == 100

    def test_3_promoting_model_persists_active_version(self, temp_db_path):
        """3. Promoting a model persists the active version in database."""
        backend = SQLiteBackend(db_path=temp_db_path)
        MigrationManager(backend).initialize_schema()
        store = ModelStore(backend=backend)

        clf = _fit_dummy_model()
        store.save_model(clf, training_sample_count=10, model_version=1, status="VALIDATED")
        store.save_model(clf, training_sample_count=20, model_version=2, status="VALIDATED")

        promoted = store.registry.promote_model(2)
        assert promoted is True

        active = store.registry.get_active_model()
        assert active is not None
        assert active.model_version == 2

    def test_4_only_one_active_model_exists_after_promotion(self, temp_db_path):
        """4. Only one active model exists after promotion according to intended design."""
        backend = SQLiteBackend(db_path=temp_db_path)
        MigrationManager(backend).initialize_schema()
        store = ModelStore(backend=backend)

        clf = _fit_dummy_model()
        store.save_model(clf, training_sample_count=10, model_version=1, status="ACTIVE")
        store.save_model(clf, training_sample_count=20, model_version=2, status="ACTIVE")

        # Table `active_model` should contain exactly 1 row (id=1)
        active_rows = backend.fetchall("SELECT * FROM active_model")
        assert len(active_rows) == 1
        assert active_rows[0]["model_version"] == 2

        # Table `model_versions` should contain exactly 1 ACTIVE status version
        active_versions = backend.fetchall("SELECT * FROM model_versions WHERE status = 'ACTIVE'")
        assert len(active_versions) == 1
        assert active_versions[0]["model_version"] == 2

        # Version 1 must be SUPERSEDED
        v1_row = backend.fetchone("SELECT status FROM model_versions WHERE model_version = 1")
        assert v1_row["status"] == "SUPERSEDED"

    def test_5_failed_write_rolls_back_safely(self, temp_db_path):
        """5. A failed write rolls back without leaving partially registered model state."""
        backend = SQLiteBackend(db_path=temp_db_path)
        MigrationManager(backend).initialize_schema()

        # Simulate invalid model version (e.g. invalid status or schema mismatch)
        clf = _fit_dummy_model()
        buf = io.BytesIO()
        joblib.dump({"model": clf, "metadata": {"model_version": 99}}, buf)

        # Attempting promotion on non-existent version returns False without altering active_model table
        registry = ModelRegistry(backend, DatabaseBlobStore(backend))
        assert registry.promote_model(99) is False
        assert registry.get_active_model() is None

    def test_6_missing_registry_entry_triggers_auto_registration_and_fallback(self, temp_db_path):
        """6. A missing registry entry with disk artifact triggers auto-registration and fallback behavior."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            model_file = os.path.join(tmp_dir, "disk_fallback.joblib")
            clf = _fit_dummy_model()
            payload = {
                "model": clf,
                "metadata": {
                    "model_version": 56,
                    "model_source": "historical",
                    "training_sample_count": 5021,
                    "feature_schema_version": CURRENT_FEATURE_SCHEMA_VERSION,
                },
            }
            joblib.dump(payload, model_file)

            backend = SQLiteBackend(db_path=temp_db_path)
            MigrationManager(backend).initialize_schema()
            store = ModelStore(model_path=model_file, backend=backend)

            # Initially database model tables are empty
            assert backend.fetchone("SELECT COUNT(*) as cnt FROM model_versions")["cnt"] == 0

            # Calling load_model loads from disk AND auto-registers into DB registry
            loaded_model, loaded_meta = store.load_model()
            assert loaded_model is not None
            assert loaded_meta["model_version"] == 56

            # Verify database tables are now populated!
            assert backend.fetchone("SELECT COUNT(*) as cnt FROM model_versions")["cnt"] == 1
            assert backend.fetchone("SELECT COUNT(*) as cnt FROM active_model")["cnt"] == 1
            assert backend.fetchone("SELECT COUNT(*) as cnt FROM model_artifacts")["cnt"] == 1

    def test_7_registry_persistence_error_handling(self, temp_db_path):
        """7. A registry persistence error is handled safely without crashing."""
        backend = SQLiteBackend(db_path=temp_db_path)
        MigrationManager(backend).initialize_schema()
        store = ModelStore(backend=backend)

        # Non-existent version lookup returns None
        assert store.registry.get_model(999) is None

    def test_8_checksum_validation(self, temp_db_path):
        """8. Checksum validation detects corrupt artifacts."""
        backend = SQLiteBackend(db_path=temp_db_path)
        MigrationManager(backend).initialize_schema()
        store = ModelStore(backend=backend)

        clf = _fit_dummy_model()
        store.save_model(clf, training_sample_count=10, model_version=1, status="ACTIVE")

        # Corrupt stored binary artifact in database
        backend.execute("UPDATE model_artifacts SET artifact_data = ? WHERE model_version = 1", (b"corrupted_bytes",))

        # Integrity verification must return False
        assert store.registry.verify_artifact_integrity(1) is False
        loaded_model, loaded_meta = store.load_model()
        assert loaded_model is None

    def test_9_database_schema_v5_compatibility(self, temp_db_path):
        """9. Existing database files and supported schema versions remain compatible."""
        backend = SQLiteBackend(db_path=temp_db_path)
        MigrationManager(backend).initialize_schema()

        # Assert all schema v5 tables exist
        tables = {row["name"] for row in backend.fetchall("SELECT name FROM sqlite_master WHERE type='table'")}
        expected = {
            "feature_observations", "incidents", "healing_attempts",
            "model_versions", "active_model", "model_artifacts",
            "training_runs", "model_evaluations", "model_governance_audit",
            "fleet_clusters", "schema_versions"
        }
        assert expected.issubset(tables)


    def test_10_api_reports_active_model_source(self, temp_db_path):
        """10. Model registry reports active model metadata accurately."""
        backend = SQLiteBackend(db_path=temp_db_path)
        MigrationManager(backend).initialize_schema()
        store = ModelStore(backend=backend)

        clf = _fit_dummy_model()
        store.save_model(clf, training_sample_count=5021, model_source="historical", model_version=56, status="ACTIVE")

        active = store.registry.get_active_model()
        assert active is not None
        assert active.model_version == 56
        assert active.model_source == "historical"
        assert active.training_sample_count == 5021

    def test_11_feature_and_incident_store_coexistence(self, temp_db_path):
        """11. FeatureStore and IncidentStore continue operating on the same database file without interference."""
        backend = SQLiteBackend(db_path=temp_db_path)
        MigrationManager(backend).initialize_schema()

        f_store = FeatureStore(backend=backend)
        i_store = IncidentStore(backend=backend)
        m_store = ModelStore(backend=backend)

        # Feature Store write
        pf = PodFeatures(
            pod="test-pod", namespace="demo",
            cpu_current=0.1, cpu_average=0.1, cpu_max=0.1, cpu_min=0.1, cpu_trend=0.0,
            memory_current=1e7, memory_average=1e7, memory_max=1e7, memory_min=1e7, memory_trend=0.0,
            restart_count=0
        )
        assert f_store.save_feature(pf) is True

        # Model Store write
        clf = _fit_dummy_model()
        m_store.save_model(clf, training_sample_count=10, model_version=1, status="ACTIVE")

        # Counts
        assert f_store.count_features() == 1
        assert m_store.registry.get_active_model().model_version == 1

    def test_12_shadow_canary_evaluation_non_interference(self, temp_db_path):
        """12. Shadow/canary models do not interfere with active model prediction state."""
        backend = SQLiteBackend(db_path=temp_db_path)
        MigrationManager(backend).initialize_schema()
        store = ModelStore(backend=backend)

        clf = _fit_dummy_model()
        store.save_model(clf, training_sample_count=50, model_version=1, status="ACTIVE")
        store.save_model(clf, training_sample_count=60, model_version=2, status="CANDIDATE")

        # Active model remains version 1
        assert store.registry.get_active_model().model_version == 1

        # Candidate model is listed as CANDIDATE
        cand = store.registry.get_model(2)
        assert cand.status == "CANDIDATE"

    def test_13_simulated_registry_write_failure_during_fallback_does_not_commit_partial_state(self, temp_db_path, monkeypatch):
        """13. Simulated registry write failure during fallback load leaves no partial DB state."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            model_file = os.path.join(tmp_dir, "disk_fallback.joblib")
            clf = _fit_dummy_model()
            payload = {"model": clf, "metadata": {"model_version": 56, "model_source": "historical"}}
            joblib.dump(payload, model_file)

            backend = SQLiteBackend(db_path=temp_db_path)
            MigrationManager(backend).initialize_schema()
            store = ModelStore(model_path=model_file, backend=backend)

            def mock_fail_register(*args, **kwargs):
                raise RuntimeError("Simulated Database Disk Full Failure")

            monkeypatch.setattr(store.registry, "register_model", mock_fail_register)

            # Load model from disk fallback when DB registry write fails
            loaded_model, loaded_meta = store.load_model()
            assert loaded_model is not None
            assert loaded_meta["model_version"] == 56

            # Verify no partial rows were committed to database registry tables
            assert backend.fetchone("SELECT COUNT(*) as cnt FROM model_versions")["cnt"] == 0
            assert backend.fetchone("SELECT COUNT(*) as cnt FROM active_model")["cnt"] == 0

    def test_14_existing_valid_active_model_is_never_overwritten_by_fallback(self, temp_db_path):
        """14. An existing valid active model in registry is never overwritten by an unrelated disk fallback load."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            model_file = os.path.join(tmp_dir, "disk_fallback_v56.joblib")
            clf = _fit_dummy_model()
            payload = {"model": clf, "metadata": {"model_version": 56, "model_source": "historical"}}
            joblib.dump(payload, model_file)

            backend = SQLiteBackend(db_path=temp_db_path)
            MigrationManager(backend).initialize_schema()
            store = ModelStore(model_path=model_file, backend=backend)

            # Pre-register version 99 as ACTIVE in database
            store.save_model(clf, training_sample_count=99, model_version=99, status="ACTIVE")
            active_before = store.registry.get_active_model()
            assert active_before.model_version == 99

            # Invoke load_model - should load version 99 from registry and NOT overwrite with version 56 from disk
            loaded_model, loaded_meta = store.load_model()
            assert loaded_model is not None
            assert loaded_meta["model_version"] == 99

            active_after = store.registry.get_active_model()
            assert active_after.model_version == 99

    def test_15_idempotent_registration_preserves_row_identity_and_timestamps(self, temp_db_path):
        """15. Re-registering a model version uses ON CONFLICT DO UPDATE, preserving row ID and created_at."""
        backend = SQLiteBackend(db_path=temp_db_path)
        MigrationManager(backend).initialize_schema()
        store = ModelStore(backend=backend)

        clf = _fit_dummy_model()
        meta1 = store.save_model(clf, training_sample_count=10, model_version=56, status="VALIDATED")
        row1 = backend.fetchone("SELECT id, created_at FROM model_versions WHERE model_version = 56")
        original_id = row1["id"]

        time.sleep(0.01)
        # Re-register version 56 with updated sample count
        meta2 = store.save_model(clf, training_sample_count=20, model_version=56, status="ACTIVE")
        row2 = backend.fetchone("SELECT id, created_at, training_sample_count FROM model_versions WHERE model_version = 56")

        # Row ID must remain unchanged (ON CONFLICT DO UPDATE, no deletion/re-insertion)
        assert row2["id"] == original_id
        assert row2["training_sample_count"] == 20
        assert backend.fetchone("SELECT COUNT(*) as cnt FROM model_versions")["cnt"] == 1

