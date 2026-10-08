"""Kubernetes API executor for remediation actions (RESTART_POD, ROLLOUT_RESTART, POD_EVICT)."""

from __future__ import annotations

import logging
import datetime
from typing import Optional
from healing.actions import HealingAction, ActionResult

logger = logging.getLogger("kubeguard-healing-executor")


class K8sExecutor:
    """Interacts with official Kubernetes Python SDK client to perform remediation actions."""

    def __init__(self, k8s_client: Optional[object] = None, apps_client: Optional[object] = None) -> None:
        self._v1 = k8s_client
        self._apps_v1 = apps_client
        self._initialized = False

    def _ensure_client(self) -> bool:
        """Initialize Kubernetes API clients if not already provided."""
        if self._v1 is not None and self._apps_v1 is not None:
            self._initialized = True
            return True

        try:
            from kubernetes import client, config as k8s_config

            try:
                k8s_config.load_incluster_config()
            except Exception:
                k8s_config.load_kube_config()

            if self._v1 is None:
                self._v1 = client.CoreV1Api()
            if self._apps_v1 is None:
                self._apps_v1 = client.AppsV1Api()

            self._initialized = True
            return True
        except Exception as e:
            logger.error(f"Failed to initialize Kubernetes API client: {e}")
            return False

    def restart_pod(self, namespace: str, pod_name: str) -> ActionResult:
        """Safely delete/restart a pod via the Kubernetes CoreV1Api."""
        if not self._ensure_client() or self._v1 is None:
            logger.error("Kubernetes client uninitialized. Cannot execute pod restart.")
            return ActionResult(
                success=False,
                action=HealingAction.RESTART_POD,
                namespace=namespace,
                target_name=pod_name,
                target_kind="Pod",
                message="Kubernetes client uninitialized",
                error_message="Client uninitialized",
            )

        try:
            logger.info(f"Executing pod deletion/restart for pod '{pod_name}' in namespace '{namespace}'.")
            self._v1.delete_namespaced_pod(
                name=pod_name,
                namespace=namespace,
                grace_period_seconds=5,
            )
            logger.info(f"Successfully sent deletion signal for pod '{pod_name}' in namespace '{namespace}'.")
            return ActionResult(
                success=True,
                action=HealingAction.RESTART_POD,
                namespace=namespace,
                target_name=pod_name,
                target_kind="Pod",
                message=f"Deletion signal sent for pod '{pod_name}'",
            )

        except Exception as e:
            logger.error(f"Error executing pod restart for '{namespace}/{pod_name}': {e}")
            return ActionResult(
                success=False,
                action=HealingAction.RESTART_POD,
                namespace=namespace,
                target_name=pod_name,
                target_kind="Pod",
                message=f"Failed to delete pod '{pod_name}'",
                error_message=str(e),
            )

    def rollout_restart_deployment(self, namespace: str, deployment_name: str) -> ActionResult:
        """Perform rollout restart of a Deployment via AppsV1Api patch."""
        if not self._ensure_client() or self._apps_v1 is None:
            return ActionResult(
                success=False,
                action=HealingAction.ROLLOUT_RESTART,
                namespace=namespace,
                target_name=deployment_name,
                target_kind="Deployment",
                message="Kubernetes client uninitialized",
                error_message="Client uninitialized",
            )

        try:
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            body = {
                "spec": {
                    "template": {
                        "metadata": {
                            "annotations": {
                                "kubeguard.io/restartedAt": now_iso
                            }
                        }
                    }
                }
            }

            logger.info(f"Executing rollout restart for Deployment '{deployment_name}' in namespace '{namespace}'.")
            self._apps_v1.patch_namespaced_deployment(
                name=deployment_name,
                namespace=namespace,
                body=body,
            )
            logger.info(f"Successfully patched Deployment '{deployment_name}' to trigger rollout restart.")
            return ActionResult(
                success=True,
                action=HealingAction.ROLLOUT_RESTART,
                namespace=namespace,
                target_name=deployment_name,
                target_kind="Deployment",
                message=f"Rollout restart triggered for Deployment '{deployment_name}'",
                metadata={"restarted_at": now_iso},
            )

        except Exception as e:
            logger.error(f"Error executing rollout restart for '{namespace}/{deployment_name}': {e}")
            return ActionResult(
                success=False,
                action=HealingAction.ROLLOUT_RESTART,
                namespace=namespace,
                target_name=deployment_name,
                target_kind="Deployment",
                message=f"Failed to trigger rollout restart for '{deployment_name}'",
                error_message=str(e),
            )

    def evict_pod(self, namespace: str, pod_name: str, respect_pdb: bool = True) -> ActionResult:
        """Evict a pod via the Kubernetes Eviction API respecting PodDisruptionBudgets."""
        if not self._ensure_client() or self._v1 is None:
            return ActionResult(
                success=False,
                action=HealingAction.POD_EVICT,
                namespace=namespace,
                target_name=pod_name,
                target_kind="Pod",
                message="Kubernetes client uninitialized",
                error_message="Client uninitialized",
            )

        try:
            from kubernetes import client

            body = client.V1Eviction(
                metadata=client.V1ObjectMeta(name=pod_name, namespace=namespace)
            )

            logger.info(f"Submitting Eviction request for pod '{pod_name}' in namespace '{namespace}'.")
            self._v1.create_namespaced_pod_eviction(
                name=pod_name,
                namespace=namespace,
                body=body,
            )
            logger.info(f"Eviction request accepted for pod '{pod_name}' in namespace '{namespace}'.")
            return ActionResult(
                success=True,
                action=HealingAction.POD_EVICT,
                namespace=namespace,
                target_name=pod_name,
                target_kind="Pod",
                message=f"Eviction request accepted for pod '{pod_name}'",
            )

        except Exception as e:
            err_str = str(e)
            logger.error(f"Error executing pod eviction for '{namespace}/{pod_name}': {e}")
            is_pdb = "429" in err_str or "disruption" in err_str.lower() or "pdb" in err_str.lower()
            msg = f"PodDisruptionBudget blocked eviction for '{pod_name}'" if is_pdb else f"Failed to evict pod '{pod_name}'"

            return ActionResult(
                success=False,
                action=HealingAction.POD_EVICT,
                namespace=namespace,
                target_name=pod_name,
                target_kind="Pod",
                message=msg,
                error_message=err_str,
                metadata={"pdb_blocked": is_pdb},
            )
