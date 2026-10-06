"""Kubernetes API executor for remediation actions."""

from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger("kubeguard-healing-executor")


class K8sExecutor:
    """Interacts with official Kubernetes Python SDK client to perform pod actions."""

    def __init__(self, k8s_client: Optional[object] = None) -> None:
        self._v1 = k8s_client
        self._initialized = False

    def _ensure_client(self) -> bool:
        """Initialize Kubernetes API client if not already provided."""
        if self._v1 is not None:
            self._initialized = True
            return True

        try:
            from kubernetes import client, config as k8s_config

            try:
                k8s_config.load_incluster_config()
            except Exception:
                k8s_config.load_kube_config()

            self._v1 = client.CoreV1Api()
            self._initialized = True
            return True
        except Exception as e:
            logger.error(f"Failed to initialize Kubernetes API client: {e}")
            return False

    def restart_pod(self, namespace: str, pod_name: str) -> bool:
        """Safely delete/restart a pod via the Kubernetes CoreV1Api."""
        if not self._ensure_client() or self._v1 is None:
            logger.error("Kubernetes client uninitialized. Cannot execute pod restart.")
            return False

        try:
            logger.info(f"Executing pod deletion/restart for pod '{pod_name}' in namespace '{namespace}'.")
            self._v1.delete_namespaced_pod(
                name=pod_name,
                namespace=namespace,
                grace_period_seconds=5,
            )
            logger.info(f"Successfully sent deletion signal for pod '{pod_name}' in namespace '{namespace}'.")
            return True

        except Exception as e:
            logger.error(f"Error executing pod restart for '{namespace}/{pod_name}': {e}")
            return False
