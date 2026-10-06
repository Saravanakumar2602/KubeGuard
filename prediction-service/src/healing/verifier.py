"""Post-remediation recovery verification module."""

from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger("kubeguard-healing-verifier")


@dataclass
class VerificationResult:
    """Outcome of healing recovery verification."""

    recovered: bool
    status: str
    message: str
    initial_risk_score: int
    final_risk_score: int


class HealingVerifier:
    """Verifies workload recovery after a remediation action."""

    def verify_recovery(
        self,
        namespace: str,
        pod: str,
        initial_risk_score: int,
        latest_risk_score: int,
        latest_risk_level: str,
        pod_running_and_ready: bool = True,
    ) -> VerificationResult:
        """Evaluate whether the pod and risk score recovered after healing."""
        if not pod_running_and_ready:
            return VerificationResult(
                recovered=False,
                status="FAILED",
                message=f"Replacement pod in namespace '{namespace}' is not yet Ready.",
                initial_risk_score=initial_risk_score,
                final_risk_score=latest_risk_score,
            )

        if latest_risk_level != "HIGH" or latest_risk_score < initial_risk_score:
            return VerificationResult(
                recovered=True,
                status="SUCCEEDED",
                message=f"Workload recovered successfully. Risk decreased from {initial_risk_score} to {latest_risk_score} ({latest_risk_level}).",
                initial_risk_score=initial_risk_score,
                final_risk_score=latest_risk_score,
            )

        return VerificationResult(
            recovered=False,
            status="FAILED",
            message=f"Workload risk remains HIGH ({latest_risk_score}). Remediation did not resolve anomaly.",
            initial_risk_score=initial_risk_score,
            final_risk_score=latest_risk_score,
        )
