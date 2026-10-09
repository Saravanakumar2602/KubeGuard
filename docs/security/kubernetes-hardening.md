# Kubernetes & Container Hardening Guide

## Pod & Container Security Context
KubeGuard containers run under a hardened PodSecurityContext and ContainerSecurityContext by default:

```yaml
podSecurityContext:
  runAsNonRoot: true
  runAsUser: 10001
  runAsGroup: 10001
  fsGroup: 10001

securityContext:
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: false
  seccompProfile:
    type: RuntimeDefault
  capabilities:
    drop:
      - ALL
```

---

## Least-Privilege RBAC
KubeGuard ServiceAccount RBAC rules are restricted to necessary resources (`pods`, `deployments`, `events`, `namespaces`, `poddisruptionbudgets`). KubeGuard never requests or requires `cluster-admin` access.

---

## Optional NetworkPolicies
Enable `networkPolicy.enabled=true` in `values.yaml` to enforce strict ingress and egress isolation.
