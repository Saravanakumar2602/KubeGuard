"""Unit tests for Phase 23 Centralized State & High Availability (Database abstraction, locks, HA rules)."""

import os
import time
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from config import KubeGuardConfig
from storage.sqlite_backend import SQLiteBackend
from storage.postgres_backend import PostgresBackend
from storage.migrations import MigrationManager
from feature_store import FeatureStore
from incident_store import IncidentStore
from model_store import ModelStore
from healing.actions import HealingAction
from healing.policy import HealingPolicy
from healing.engine import HealingEngine


class TestDatabaseBackends(unittest.TestCase):
    """Test SQLite and PostgreSQL backend abstraction functionality."""

    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp()
        self.sqlite = SQLiteBackend(db_path=self.db_path)

    def tearDown(self):
        self.sqlite.close()
        os.close(self.db_fd)
        os.unlink(self.db_path)

    def test_sqlite_backend_health_and_query(self):
        self.assertTrue(self.sqlite.is_healthy())
        self.assertEqual(self.sqlite.backend_type, "sqlite")

        self.sqlite.execute("CREATE TABLE test_table (id INTEGER PRIMARY KEY, name TEXT)")
        count = self.sqlite.execute("INSERT INTO test_table (name) VALUES (?)", ("test1",))
        self.assertEqual(count, 1)

        row = self.sqlite.fetchone("SELECT * FROM test_table WHERE name = ?", ("test1",))
        self.assertIsNotNone(row)
        self.assertEqual(row["name"], "test1")

        rows = self.sqlite.fetchall("SELECT * FROM test_table")
        self.assertEqual(len(rows), 1)

    def test_sqlite_distributed_lock(self):
        lock_key = "healing_lock:demo:api"
        # Replica 1 acquires lock
        acquired1 = self.sqlite.acquire_lock(lock_key, owner_id="replica-1", ttl_seconds=60.0)
        self.assertTrue(acquired1)

        # Replica 2 attempts acquire on active lock -> BLOCKED
        acquired2 = self.sqlite.acquire_lock(lock_key, owner_id="replica-2", ttl_seconds=60.0)
        self.assertFalse(acquired2)

        # Replica 1 releases lock
        released = self.sqlite.release_lock(lock_key, owner_id="replica-1")
        self.assertTrue(released)

        # Replica 2 acquires lock after release -> ALLOWED
        acquired3 = self.sqlite.acquire_lock(lock_key, owner_id="replica-2", ttl_seconds=60.0)
        self.assertTrue(acquired3)

    def test_postgres_backend_query_conversion(self):
        pg = PostgresBackend(host="localhost", port=5432)
        self.assertEqual(pg.backend_type, "postgresql")
        converted = pg._convert_query("SELECT * FROM test WHERE a = ? AND b = ?")
        self.assertEqual(converted, "SELECT * FROM test WHERE a = %s AND b = %s")

    def test_sqlite_file_permission_resilience(self):
        """Verify SQLiteBackend initializes cleanly and handles existing database files."""
        self.assertTrue(os.path.exists(self.db_path))
        backend = SQLiteBackend(db_path=self.db_path)
        self.assertTrue(backend.is_healthy())

    def test_sqlite_permission_error_raised_when_unwritable(self):
        """Verify SQLiteBackend raises PermissionError when database file is unwritable."""
        with patch("os.access") as mock_access:
            mock_access.return_value = False
            with self.assertRaises(PermissionError) as ctx:
                SQLiteBackend(db_path=self.db_path)
            self.assertIn("is not writable", str(ctx.exception))

    def test_migration_manager(self):
        migrator = MigrationManager(self.sqlite)
        migrator.initialize_schema()
        version = migrator.get_current_version()
        self.assertGreaterEqual(version, 1)


class TestHAConfigValidation(unittest.TestCase):
    """Test HA configuration startup validation rules."""

    def test_sqlite_multi_replica_invalid(self):
        os.environ["DATABASE_BACKEND"] = "sqlite"
        os.environ["REPLICA_COUNT"] = "2"
        with self.assertRaises(ValueError) as ctx:
            KubeGuardConfig.from_env()
        self.assertIn("PostgreSQL is required for multi-replica", str(ctx.exception))
        del os.environ["REPLICA_COUNT"]

    def test_postgresql_missing_host_invalid(self):
        os.environ["DATABASE_BACKEND"] = "postgresql"
        os.environ["DATABASE_HOST"] = ""
        os.environ["REPLICA_COUNT"] = "1"
        with self.assertRaises(ValueError) as ctx:
            KubeGuardConfig.from_env()
        self.assertIn("DATABASE_HOST must be provided", str(ctx.exception))
        del os.environ["DATABASE_BACKEND"]
        del os.environ["DATABASE_HOST"]


class TestDistributedHealingAndCooldown(unittest.TestCase):
    """Test distributed lock, duplicate healing block, and shared cooldown across replicas."""

    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp()
        self.backend = SQLiteBackend(db_path=self.db_path)
        self.config = KubeGuardConfig(
            healing_enabled=True,
            healing_dry_run=False,
            healing_cooldown_seconds=300,
            healing_allowed_actions=["restart"],
        )
        self.incident_store = IncidentStore(backend=self.backend)
        self.k8s_executor = MagicMock()
        self.k8s_executor.restart_pod.return_value = True

        self.engine_replica1 = HealingEngine(config=self.config, executor=self.k8s_executor)
        self.engine_replica2 = HealingEngine(config=self.config, executor=self.k8s_executor)

    def tearDown(self):
        self.backend.close()
        os.close(self.db_fd)
        os.unlink(self.db_path)

    def test_duplicate_healing_blocked_by_distributed_lock(self):
        """Replica 1 acquires lock during execution -> Replica 2 blocked by active lock."""
        # Mock executor to simulate slow execution on Replica 1
        def slow_restart(namespace, pod_name):
            # Attempt execution on Replica 2 while Replica 1 holds lock
            rec2 = self.engine_replica2.process_incident(
                incident_id="inc-ha-1",
                namespace="demo",
                pod="api-123",
                risk_level="HIGH",
                risk_score=85,
                incident_created_at=time.time() - 100,
                incident_store=self.incident_store,
            )
            self.assertEqual(rec2["status"], "BLOCKED")
            self.assertIn("Distributed lock active", rec2["reason"])
            return True

        self.k8s_executor.restart_pod.side_effect = slow_restart

        rec1 = self.engine_replica1.process_incident(
            incident_id="inc-ha-1",
            namespace="demo",
            pod="api-123",
            risk_level="HIGH",
            risk_score=85,
            incident_created_at=time.time() - 100,
            incident_store=self.incident_store,
        )

        self.assertEqual(rec1["status"], "SUCCEEDED")
        self.incident_store.record_healing_attempt(rec1)

    def test_shared_cooldown_across_replicas(self):
        """Replica 1 completes action -> Replica 2 sees cooldown from shared DB store."""
        now = time.time()
        rec1 = {
            "attempt_id": "att-rep1",
            "incident_id": "inc-rep1",
            "namespace": "demo",
            "pod": "api-123",
            "action": "restart",
            "reason": "Replica 1 restart",
            "requested_at": now - 30,  # 30s ago (< 300s cooldown)
            "completed_at": now - 25,
            "status": "SUCCEEDED",
            "dry_run": False,
            "verification_result": "Verified",
            "error_message": "",
        }
        self.incident_store.record_healing_attempt(rec1)

        # Replica 2 evaluates same workload 30 seconds later
        rec2 = self.engine_replica2.process_incident(
            incident_id="inc-rep2",
            namespace="demo",
            pod="api-123",
            risk_level="HIGH",
            risk_score=85,
            incident_created_at=now - 200,
            incident_store=self.incident_store,
        )

        self.assertEqual(rec2["status"], "BLOCKED")
        self.assertIn("Cooldown active", rec2["reason"])


if __name__ == "__main__":
    unittest.main()
