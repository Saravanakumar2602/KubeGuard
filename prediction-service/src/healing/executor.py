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

    @staticmethod
    def verify_webhook_signature(body_bytes: bytes, signature_header: str, secret: str) -> bool:
        """Verify HMAC SHA-256 signature header using constant-time comparison."""
        import hmac
        import hashlib
        import secrets

        if not secret or not signature_header:
            return False

        if signature_header.startswith("sha256="):
            signature_header = signature_header[7:]

        expected_sig = hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
        return secrets.compare_digest(signature_header, expected_sig)

    def execute_webhook(
        self,
        url: str,
        namespace: str,
        pod: str,
        incident_id: str = "",
        risk_level: str = "",
        risk_score: int = 0,
        method: str = "POST",
        timeout: float = 10.0,
        secret: str = "",
        custom_headers: str = "",
    ) -> ActionResult:
        """Execute a custom remediation webhook HTTP call with HMAC signature, URL validation, and SSRF safeguards."""
        import json
        import hmac
        import hashlib
        import requests
        from urllib.parse import urlparse

        if not url:
            return ActionResult(
                success=False,
                action=HealingAction.WEBHOOK,
                namespace=namespace,
                target_name=pod or "webhook",
                target_kind="Webhook",
                message="Webhook URL not configured",
                error_message="Missing WEBHOOK_URL",
            )

        # 1. URL Scheme & Credentials Validation
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            return ActionResult(
                success=False,
                action=HealingAction.WEBHOOK,
                namespace=namespace,
                target_name=pod or "webhook",
                target_kind="Webhook",
                message="Invalid webhook URL scheme",
                error_message=f"Unsupported scheme '{parsed.scheme}'. Must be http or https.",
            )

        if parsed.username or parsed.password:
            return ActionResult(
                success=False,
                action=HealingAction.WEBHOOK,
                namespace=namespace,
                target_name=pod or "webhook",
                target_kind="Webhook",
                message="Embedded credentials rejected",
                error_message="Webhook URL must not contain embedded username/password.",
            )

        # 2. Basic SSRF Cloud Metadata Guard
        hostname = (parsed.hostname or "").lower()
        if hostname in {"169.254.169.254", "metadata.google.internal", "169.254.169.253"}:
            return ActionResult(
                success=False,
                action=HealingAction.WEBHOOK,
                namespace=namespace,
                target_name=pod or "webhook",
                target_kind="Webhook",
                message="Cloud metadata endpoint blocked",
                error_message=f"Destination '{hostname}' is a restricted metadata address.",
            )

        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        workload = pod.split("-")[0] if pod else "workload"

        payload_dict = {
            "event": "kubeguard.remediation.webhook",
            "incident_id": incident_id,
            "namespace": namespace,
            "pod": pod,
            "workload": workload,
            "risk_level": risk_level,
            "risk_score": risk_score,
            "timestamp": now_iso,
        }
        body_bytes = json.dumps(payload_dict).encode("utf-8")

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "KubeGuard-AutoHealing/0.1.6",
        }

        # Parse custom headers
        if custom_headers:
            for item in custom_headers.split(","):
                if ":" in item:
                    k, v = item.split(":", 1)
                    headers[k.strip()] = v.strip()

        # Add HMAC signature if secret is provided
        if secret:
            sig = hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
            headers["X-KubeGuard-Signature"] = f"sha256={sig}"


        import time
        start_time = time.time()
        try:
            from metrics import kubeguard_webhook_requests_total, kubeguard_webhook_duration_seconds
        except Exception:
            kubeguard_webhook_requests_total = None
            kubeguard_webhook_duration_seconds = None

        try:
            logger.info(f"Dispatching Webhook {method} request to '{url}' for incident '{incident_id}'.")
            resp = requests.request(
                method=method.upper(),
                url=url,
                data=body_bytes,
                headers=headers,
                timeout=timeout,
            )
            duration = time.time() - start_time
            if kubeguard_webhook_duration_seconds:
                kubeguard_webhook_duration_seconds.observe(duration)
            if kubeguard_webhook_requests_total:
                kubeguard_webhook_requests_total.labels(status_code=str(resp.status_code)).inc()

            success = 200 <= resp.status_code < 300
            msg = f"Webhook returned HTTP {resp.status_code}"

            return ActionResult(
                success=success,
                action=HealingAction.WEBHOOK,
                namespace=namespace,
                target_name=pod or workload,
                target_kind="Webhook",
                message=msg,
                error_message="" if success else f"HTTP {resp.status_code}: {resp.text[:200]}",
                metadata={"status_code": resp.status_code, "url": url},
            )

        except Exception as e:
            duration = time.time() - start_time
            if kubeguard_webhook_duration_seconds:
                kubeguard_webhook_duration_seconds.observe(duration)
            if kubeguard_webhook_requests_total:
                kubeguard_webhook_requests_total.labels(status_code="error").inc()

            logger.error(f"Error executing webhook request to '{url}': {e}")
            return ActionResult(
                success=False,
                action=HealingAction.WEBHOOK,
                namespace=namespace,
                target_name=pod or workload,
                target_kind="Webhook",
                message=f"Webhook request failed: {e}",
                error_message=str(e),
                metadata={"url": url},
            )

