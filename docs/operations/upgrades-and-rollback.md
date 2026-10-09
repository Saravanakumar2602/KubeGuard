# KubeGuard Upgrades, Rollbacks & Disaster Recovery Guide

## Helm Deployment Upgrades

Upgrades are designed to be zero-downtime and safe. Persistent state stored in PostgreSQL or SQLite PVCs is preserved across chart updates.

### Configuration-Only Upgrade
```bash
helm upgrade kubeguard ./helm/kubeguard \
  --namespace kubeguard \
  -f ./helm/kubeguard/values-production.yaml
```

### Pre-Upgrade Backup Best Practice
Before major upgrades, create a database backup:

```bash
kubeguard backup create --output /data/backups/pre-upgrade-backup.db
```

---

## Model Rollbacks
If a newly promoted ML model exhibits drift or unexpected risk scoring behavior, operators can safely roll back to the previous model version via CLI or API.

```bash
kubeguard model history
kubeguard model rollback --version 1
```

---

## Helm Rollback
To revert to a previous Helm release revision:

```bash
helm history kubeguard -n kubeguard
helm rollback kubeguard <REVISION> -n kubeguard
```
