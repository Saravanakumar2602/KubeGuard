# Software Supply-Chain Security Guide

## Software Bill of Materials (SBOM)
KubeGuard publishes SPDX 2.3 format SBOM manifests for release artifacts under `security/sbom/kubeguard-spdx-sbom.json`.

---

## Dependency & Vulnerability Auditing
- Dependencies are pinned in `prediction-service/requirements.txt` and `pyproject.toml`.
- CI automated scans run `bandit` security linting and validate all Helm profile deployment manifests on every pull request.

---

## Secret Scanning
CI workflows prohibit committed secrets or plain-text credentials in source control or Helm templates.
