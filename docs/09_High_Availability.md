# Centralized State & High Availability Architecture (Phase 23)

This document describes KubeGuard AI's **High Availability (HA)** architecture, database abstraction layer, versioned migration framework, distributed healing locks, and multi-replica deployment specifications.

---

## 1. Overview & Goal

KubeGuard AI supports horizontal scaling across multiple active replicas (`replicaCount > 1`). To prevent state divergence, duplicate incident creation, or simultaneous auto-healing executions across workers, KubeGuard introduces a centralized **PostgreSQL** database backend while preserving embedded **SQLite** for single-replica / local development.

```
                     Kubernetes Cluster
                            │
              ┌─────────────┼─────────────┐
              ▼             ▼             ▼
         KubeGuard-1   KubeGuard-2   KubeGuard-3
              │             │             │
              └─────────────┼─────────────┘
                            ▼
                       PostgreSQL
                            │
             ┌──────────────┼──────────────┐
             ▼              ▼              ▼
         Features       Incidents       Healing
                                         Locks
```

---

## 2. Database Abstraction Layer (`storage/`)

Business logic in KubeGuard relies on the `DatabaseBackend` abstract base class rather than database-specific queries:

```
                          DatabaseBackend
                                 │
                   ┌─────────────┴─────────────┐
                   ▼                           ▼
             SQLiteBackend              PostgresBackend
          (Single-Replica / Dev)     (Multi-Replica / HA)
```

- **`SQLiteBackend`**: Uses `sqlite3` with WAL mode (`PRAGMA journal_mode=WAL;`), `busy_timeout=5000`, and foreign key enforcement.
- **`PostgresBackend`**: Uses `psycopg2` with thread-safe connection pooling (`ThreadedConnectionPool`), parameter translation (`?` -> `%s`), and transactional row locking.
- **`MigrationManager`**: Executes versioned SQL migrations (`schema_versions` table) across both backends seamlessly.

---

## 3. Distributed Coordination & Locking

### A. Distributed Healing Lock (`healing_locks`)
To prevent two replicas from executing remediation actions simultaneously on the same workload:

```sql
CREATE TABLE IF NOT EXISTS healing_locks (
    lock_key VARCHAR(255) PRIMARY KEY,
    owner_id VARCHAR(255) NOT NULL,
    acquired_at DOUBLE PRECISION NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL
);
```

1. Before initiating any action (`RESTART_POD`, `ROLLOUT_RESTART`, `POD_EVICT`), the worker attempts to acquire an atomic database lock on `healing_lock:<namespace>:<workload>`.
2. If another replica holds an active lock, the secondary worker receives `lock_acquired = False`, records `status = BLOCKED`, and skips execution.
3. Upon completion, the active worker releases the lock cleanly.

### B. Distributed Cooldown & Rate Limiting
- `HealingPolicy` and `HealingEngine` query the shared `healing_attempts` table directly from the centralized database backend.
- Cooldowns (`300s`) and hourly action counts (`3/hour`) are calculated cluster-wide across all active replicas.

### C. Distributed Model Training Lock
- Periodic Isolation Forest model retraining in background workers acquires a distributed lock (`model_training_lock`) before initiating training to prevent concurrent joblib serialization conflicts.

---

## 4. Configuration & Startup Validation

| Environment Variable | Description | Default |
|---|---|---|
| `DATABASE_BACKEND` | `sqlite` or `postgresql` | `sqlite` |
| `DATABASE_HOST` | PostgreSQL server hostname / service URL | `localhost` |
| `DATABASE_PORT` | PostgreSQL port | `5432` |
| `DATABASE_NAME` | Database name | `kubeguard` |
| `DATABASE_USER` | Database user | `postgres` |
| `DATABASE_PASSWORD` | Database password (from Secret) | `""` |
| `DATABASE_SSLMODE` | SSL Mode (`disable`, `require`, etc.) | `disable` |
| `REPLICA_COUNT` | Number of KubeGuard deployment replicas | `1` |

### Validation Rules
- **Rule 1**: Setting `DATABASE_BACKEND=sqlite` with `REPLICA_COUNT > 1` triggers a startup `ValueError` explaining that PostgreSQL is required for multi-replica deployments.
- **Rule 2**: Setting `DATABASE_BACKEND=postgresql` requires a non-empty `DATABASE_HOST`.

---

## 5. Helm HA Deployment Example

```yaml
replicaCount: 3

database:
  backend: postgresql
  postgresql:
    host: "postgres.monitoring.svc.cluster.local"
    port: 5432
    name: "kubeguard"
    user: "kubeguard"
    existingSecret: "kubeguard-db-secret"
    secretKey: "db-password"
    sslMode: "require"
    poolSize: 10
    maxOverflow: 20
```
