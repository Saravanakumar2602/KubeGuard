# KubeGuard Authentication and Authorization Guide

## Overview
KubeGuard supports token-based authentication for its FastAPI endpoints and Fleet control plane APIs.

---

## Prediction API Authentication
When `API_AUTH_ENABLED=true`, all prediction, model management, incident, and healing endpoints require a valid Bearer token passed in the HTTP `Authorization` header.

```http
GET /incidents HTTP/1.1
Host: kubeguard-prediction-service:8000
Authorization: Bearer <API_TOKEN>
```

### Constant-Time Verification
Token verification uses Python's `secrets.compare_digest()` to prevent timing attacks.

---

## Fleet Multi-Cluster Authorization
Fleet Hub and Fleet Agent synchronization endpoints authenticate requests using `FleetAuthorizer`.

Roles:
- `fleet_admin`: Full administrative control over fleet rollouts and policies.
- `cluster_agent`: Telemetry push, heartbeat, and incident sync permission. Cannot mutate other clusters.
- `read_only`: Read-only access to status and monitoring endpoints.
