#!/usr/bin/env python3
"""Automated Kind Cluster E2E Orchestrator for KubeGuard Auto-Healing.

Performs:
1. Kind cluster creation (kubeguard-e2e)
2. Image building & loading (kubeguard-prediction-service:0.1.6)
3. Target namespace creation (kubeguard-e2e, kubeguard)
4. Deployment of Prometheus & KubeGuard Helm release
5. E2E workload deployment (kubernetes/manifests/e2e-healing-test.yaml)
6. E2E Test execution
7. Failure diagnostic collection
8. Cluster cleanup
"""

import sys
import time
import subprocess
import argparse
import os

CLUSTER_NAME = "kubeguard-e2e"
E2E_NAMESPACE = "kubeguard-e2e"
KG_NAMESPACE = "kubeguard"


def run_cmd(cmd: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    print(f"--> Executing: {cmd}")
    res = subprocess.run(cmd, shell=True, check=check, text=True, capture_output=capture)
    return res


def create_kind_cluster():
    print("=== Step 1: Creating Kind Cluster ===")
    res = run_cmd(f"kind get clusters", check=False, capture=True)
    if CLUSTER_NAME in (res.stdout or ""):
        print(f"Cluster '{CLUSTER_NAME}' already exists. Reusing existing cluster.")
    else:
        run_cmd(f"kind create cluster --name {CLUSTER_NAME}")
    run_cmd(f"kubectl config use-context kind-{CLUSTER_NAME}")


def build_and_load_image():
    print("=== Step 2: Building & Loading Local Image ===")
    run_cmd("docker build -t kubeguard-prediction-service:0.1.6 -f prediction-service/Dockerfile .")
    run_cmd(f"kind load docker-image kubeguard-prediction-service:0.1.6 --name {CLUSTER_NAME}")


def setup_namespaces_and_manifests():
    print("=== Step 3: Setting up Namespaces & Test Workloads ===")
    run_cmd(f"kubectl apply -f kubernetes/manifests/e2e-namespace.yaml")
    run_cmd(f"kubectl apply -f kubernetes/manifests/kubeguard-namespace.yaml")
    run_cmd(f"kubectl apply -f kubernetes/manifests/e2e-healing-test.yaml")


def install_kubeguard_helm():
    print("=== Step 4: Deploying KubeGuard Helm Chart ===")
    run_cmd(
        f"helm upgrade --install kubeguard helm/kubeguard "
        f"--namespace {KG_NAMESPACE} "
        f"--set healing.enabled=true "
        f"--set healing.dryRun=true "
        f"--set monitoring.namespaces={E2E_NAMESPACE} "
        f"--set image.repository=kubeguard-prediction-service "
        f"--set image.tag=0.1.6 "
        f"--set image.pullPolicy=Never"
    )


def collect_diagnostics():
    print("=== Collecting Diagnostic Logs on Failure ===")
    run_cmd(f"kubectl get pods -A", check=False)
    run_cmd(f"kubectl describe pod -n {E2E_NAMESPACE}", check=False)
    run_cmd(f"kubectl logs -n {KG_NAMESPACE} -l app.kubernetes.io/name=kubeguard --tail=200", check=False)


def run_e2e_tests():
    print("=== Step 5: Executing E2E Test Suite ===")
    try:
        run_cmd(
            'python -m pytest "prediction-service/tests/test_auto_healing_e2e.py" -v'
        )
        print("=== E2E Test Suite Passed Successfully! ===")
    except subprocess.CalledProcessError:
        collect_diagnostics()
        sys.exit(1)


def cleanup_cluster():
    print("=== Step 6: Cleaning Up Kind Cluster ===")
    run_cmd(f"kind delete cluster --name {CLUSTER_NAME}", check=False)


def main():
    parser = argparse.ArgumentParser(description="KubeGuard E2E Auto-Healing Test Runner")
    parser.add_argument("--up-only", action="store_true", help="Only bring up cluster and deploy")
    parser.add_argument("--down-only", action="store_true", help="Only destroy cluster")
    parser.add_argument("--skip-build", action="store_true", help="Skip Docker build")
    args = parser.parse_args()

    if args.down_only:
        cleanup_cluster()
        return

    try:
        create_kind_cluster()
        if not args.skip_build:
            build_and_load_image()
        setup_namespaces_and_manifests()
        install_kubeguard_helm()

        if not args.up_only:
            run_e2e_tests()
            cleanup_cluster()

    except Exception as e:
        print(f"E2E Execution Error: {e}")
        collect_diagnostics()
        cleanup_cluster()
        sys.exit(1)


if __name__ == "__main__":
    main()
