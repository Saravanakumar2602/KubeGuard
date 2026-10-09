# KubeGuard Configuration Reference

KubeGuard is configured via process environment variables or Helm values.

---

## Key Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `PROMETHEUS_URL` | `http://localhost:9090` | Prometheus server base URL |
| `MONITOR_NAMESPACES` | `demo,kubeguard-test` | Comma-separated target namespaces |
| `MONITOR_INTERVAL_SECONDS` | `30` | Telemetry polling interval |
| `DATABASE_BACKEND` | `sqlite` | Persistence backend: `sqlite` or `postgresql` |
| `DATABASE_HOST` | `localhost` | PostgreSQL host (required for `postgresql`) |
| `DATABASE_PORT` | `5432` | PostgreSQL port |
| `REPLICA_COUNT` | `1` | API replica count (`sqlite` requires `replica_count=1`) |
| `API_AUTH_ENABLED` | `false` | Enable HTTP Bearer API authentication |
| `API_TOKEN` | `""` | API authentication token |
| `HEALING_ENABLED` | `false` | Enable automated healing (Default: `false`) |
| `HEALING_DRY_RUN` | `true` | Dry-run mode for healing actions (Default: `true`) |
| `FLEET_ENABLED` | `false` | Enable multi-cluster fleet synchronization |

---

## Configuration Precedence & Startup Rules
1. Process environment variables override default values.
2. Incompatible deployment combinations fail fast at startup:
   - `DATABASE_BACKEND=sqlite` with `REPLICA_COUNT > 1` is rejected.
   - `DATABASE_BACKEND=postgresql` with empty `DATABASE_HOST` is rejected.
   - `API_AUTH_ENABLED=true` with empty `API_TOKEN` is rejected.
   - `FLEET_ENABLED=true` with role `agent` and empty `FLEET_HUB_URL` is rejected.
3. Secret values (`API_TOKEN`, `DATABASE_PASSWORD`, `WEBHOOK_SECRET`, `FLEET_AUTH_TOKEN`) are automatically redacted in startup logs and diagnostic outputs.
