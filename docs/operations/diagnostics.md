# KubeGuard Diagnostics Reference

`kubeguard diagnostics` is the principal operational health check tool for SREs and cluster administrators.

---

## Checked Components

| Component | Verified Condition | Possible Statuses |
| :--- | :--- | :--- |
| **API** | HTTP process responsiveness | `HEALTHY`, `UNREACHABLE` |
| **Database** | DB connection pool ping (`is_healthy()`) | `HEALTHY`, `UNHEALTHY` |
| **Prometheus** | Query latency and connectivity (`up` query) | `HEALTHY`, `DEGRADED`, `UNREACHABLE` |
| **Kubernetes API** | Cluster client initialization | `HEALTHY`, `UNREACHABLE` |
| **Worker** | Background thread vitality & heartbeat freshness | `HEALTHY`, `DEGRADED`, `UNHEALTHY` |
| **Active Model** | Model registry active version | `v1`, `v2`, ... |
| **Model Integrity** | SHA-256 artifact verification | `VERIFIED`, `BOOTSTRAP`, `CORRUPTED` |
| **Fleet** | Fleet Agent/Hub enablement | `DISABLED`, `ACTIVE (AGENT)`, `ACTIVE (HUB)` |
| **Healing** | Safety mode and configuration | `DISABLED`, `DRY-RUN`, `ACTIVE` |
| **Configuration** | Environment startup validation | `VALID`, `INVALID` |

---

## Diagnostic Output Examples

### Standard Terminal Output
```
KubeGuard Diagnostics
=====================
  API                  HEALTHY        
  Database             HEALTHY        
  Prometheus           HEALTHY        
  Kubernetes API       HEALTHY        
  Worker               HEALTHY        
  Active Model         v1             
  Model Integrity      VERIFIED       
  Fleet                DISABLED       
  Healing              DISABLED       
  Configuration        VALID          
-------------------------------------
Overall: HEALTHY
```

### JSON Machine-Readable Output
```json
{
  "overall": "HEALTHY",
  "timestamp": "2026-10-09T14:30:00Z",
  "checks": {
    "api": "HEALTHY",
    "database": "HEALTHY",
    "prometheus": "HEALTHY",
    "kubernetes_api": "HEALTHY",
    "worker": "HEALTHY",
    "active_model": "v1",
    "model_integrity": "VERIFIED",
    "fleet": "DISABLED",
    "healing": "DISABLED",
    "configuration": "VALID"
  },
  "details": {
    "database_backend": "sqlite",
    "worker_running": true,
    "model_source": "bootstrap",
    "replica_count": 1
  }
}
```
