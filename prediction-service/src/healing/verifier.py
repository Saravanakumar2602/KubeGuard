"""Post-remediation recovery verification module supporting multi-action verification."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional
from healing.actions import HealingAction

logger = logging.getLogger("kubeguard-healing-verifier")


@dataclass
class VerificationResult:
    """Outcome of healing recovery verification."""

    recovered: bool
    status: str
    message: str
    initial_risk_score: int
    final_risk_score: int
    action: HealingAction = HealingAction.RESTART_POD


class HealingVerifier:
    """Verifies workload recovery after remediation actions (RESTART_POD, ROLLOUT_RESTART, POD_EVICT)."""

    def verify_recovery(
        self,
        namespace: str,
        pod: str,
        initial_risk_score: int,
        latest_risk_score: int,
        latest_risk_level: str,
        pod_running_and_ready: bool = True,
        action: HealingAction = HealingAction.RESTART_POD,
        deployment_ready: bool = True,
    ) -> VerificationResult:
        """Evaluate whether the target workload and risk score recovered after healing."""
        if action == HealingAction.ROLLOUT_RESTART:
            return self.verify_rollout_restart(
                namespace=namespace,
                deployment=pod.split("-")[0],
                initial_risk_score=initial_risk_score,
                latest_risk_score=latest_risk_score,
                latest_risk_level=latest_risk_level,
                deployment_ready=deployment_ready,
            )

        if action == HealingAction.POD_EVICT:
            return self.verify_pod_eviction(
                namespace=namespace,
                pod=pod,
                initial_risk_score=initial_risk_score,
                latest_risk_score=latest_risk_score,
                latest_risk_level=latest_risk_level,
                pod_running_and_ready=pod_running_and_ready,
            )

        if action == HealingAction.WEBHOOK:
            return self.verify_webhook(
                namespace=namespace,
                pod=pod,
                initial_risk_score=initial_risk_score,
                latest_risk_score=latest_risk_score,
                latest_risk_level=latest_risk_level,
            )

        # Default RESTART_POD verification
        return self.verify_restart_pod(
            namespace=namespace,
            pod=pod,
            initial_risk_score=initial_risk_score,
            latest_risk_score=latest_risk_score,
            latest_risk_level=latest_risk_level,
            pod_running_and_ready=pod_running_and_ready,
        )

    def verify_restart_pod(
        self,
        namespace: str,
        pod: str,
        initial_risk_score: int,
        latest_risk_score: int,
        latest_risk_level: str,
        pod_running_and_ready: bool = True,
    ) -> VerificationResult:
        """Verify pod deletion / restart recovery."""
        if not pod_running_and_ready:
            return VerificationResult(
                recovered=False,
                status="FAILED",
                message=f"Replacement pod in namespace '{namespace}' is not yet Ready.",
                initial_risk_score=initial_risk_score,
                final_risk_score=latest_risk_score,
                action=HealingAction.RESTART_POD,
            )

        if latest_risk_level != "HIGH" or latest_risk_score < initial_risk_score:
            return VerificationResult(
                recovered=True,
                status="SUCCEEDED",
                message=f"Workload recovered successfully after pod restart. Risk decreased from {initial_risk_score} to {latest_risk_score} ({latest_risk_level}).",
                initial_risk_score=initial_risk_score,
                final_risk_score=latest_risk_score,
                action=HealingAction.RESTART_POD,
            )

        return VerificationResult(
            recovered=False,
            status="FAILED",
            message=f"Workload risk remains HIGH ({latest_risk_score}) after pod restart. Remediation did not resolve anomaly.",
            initial_risk_score=initial_risk_score,
            final_risk_score=latest_risk_score,
            action=HealingAction.RESTART_POD,
        )

    def verify_rollout_restart(
        self,
        namespace: str,
        deployment: str,
        initial_risk_score: int,
        latest_risk_score: int,
        latest_risk_level: str,
        deployment_ready: bool = True,
    ) -> VerificationResult:
        """Verify Deployment rollout restart recovery."""
        if not deployment_ready:
            return VerificationResult(
                recovered=False,
                status="FAILED",
                message=f"Deployment '{deployment}' in namespace '{namespace}' rollout has not completed or pods not ready.",
                initial_risk_score=initial_risk_score,
                final_risk_score=latest_risk_score,
                action=HealingAction.ROLLOUT_RESTART,
            )

        if latest_risk_level != "HIGH" or latest_risk_score < initial_risk_score:
            return VerificationResult(
                recovered=True,
                status="SUCCEEDED",
                message=f"Deployment '{deployment}' rollout completed and workload recovered. Risk decreased from {initial_risk_score} to {latest_risk_score} ({latest_risk_level}).",
                initial_risk_score=initial_risk_score,
                final_risk_score=latest_risk_score,
                action=HealingAction.ROLLOUT_RESTART,
            )

        return VerificationResult(
            recovered=False,
            status="FAILED",
            message=f"Deployment '{deployment}' risk remains HIGH ({latest_risk_score}) after rollout restart.",
            initial_risk_score=initial_risk_score,
            final_risk_score=latest_risk_score,
            action=HealingAction.ROLLOUT_RESTART,
        )

    def verify_pod_eviction(
        self,
        namespace: str,
        pod: str,
        initial_risk_score: int,
        latest_risk_score: int,
        latest_risk_level: str,
        pod_running_and_ready: bool = True,
    ) -> VerificationResult:
        """Verify pod eviction recovery."""
        if not pod_running_and_ready:
            return VerificationResult(
                recovered=False,
                status="FAILED",
                message=f"Replacement pod after eviction in namespace '{namespace}' is not yet Ready.",
                initial_risk_score=initial_risk_score,
                final_risk_score=latest_risk_score,
                action=HealingAction.POD_EVICT,
            )

        if latest_risk_level != "HIGH" or latest_risk_score < initial_risk_score:
            return VerificationResult(
                recovered=True,
                status="SUCCEEDED",
                message=f"Pod eviction recovered workload. Risk decreased from {initial_risk_score} to {latest_risk_score} ({latest_risk_level}).",
                initial_risk_score=initial_risk_score,
                final_risk_score=latest_risk_score,
                action=HealingAction.POD_EVICT,
            )

        return VerificationResult(
            recovered=False,
            status="FAILED",
            message=f"Workload risk remains HIGH ({latest_risk_score}) after pod eviction.",
            initial_risk_score=initial_risk_score,
            final_risk_score=latest_risk_score,
            action=HealingAction.POD_EVICT,
        )

    def verify_webhook(
        self,
        namespace: str,
        pod: str,
        initial_risk_score: int,
        latest_risk_score: int,
        latest_risk_level: str,
    ) -> VerificationResult:
        """Verify custom webhook remediation recovery."""
        if latest_risk_level != "HIGH" or latest_risk_score < initial_risk_score:
            return VerificationResult(
                recovered=True,
                status="SUCCEEDED",
                message=f"Custom webhook remediation recovered workload. Risk decreased from {initial_risk_score} to {latest_risk_score} ({latest_risk_level}).",
                initial_risk_score=initial_risk_score,
                final_risk_score=latest_risk_score,
                action=HealingAction.WEBHOOK,
            )

        return VerificationResult(
            recovered=False,
            status="FAILED",
            message=f"Workload risk remains HIGH ({latest_risk_score}) after webhook remediation.",
            initial_risk_score=initial_risk_score,
            final_risk_score=latest_risk_score,
            action=HealingAction.WEBHOOK,
        )

