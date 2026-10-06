"""Policy engine for auto-healing decision checks."""

from __future__ import annotations

import time
import logging
from dataclasses import dataclass
from typing import List, Optional

from config import KubeGuardConfig
from healing.actions import HealingAction

logger = logging.getLogger("kubeguard-healing-policy")


@dataclass
class PolicyDecision:
    """Result of policy evaluation for an incident."""

    allowed: bool
    action: HealingAction
    reason: str
    dry_run: bool
    incident_id: str
    namespace: str
    pod: str
    risk_level: str
    risk_score: int


class HealingPolicy:
    """Evaluates safety rules and constraints before permitting remediation actions."""

    def __init__(self, config: KubeGuardConfig) -> None:
        self.config = config

    def evaluate(
        self,
        incident_id: str,
        namespace: str,
        pod: str,
        risk_level: str,
        risk_score: int,
        incident_created_at: float,
        last_action_timestamp: Optional[float] = None,
        hourly_action_count: int = 0,
        active_attempt_running: bool = False,
    ) -> PolicyDecision:
        """Evaluate 10 safety conditions to determine if healing is allowed."""

        # 1. Global healing enabled check
        if not self.config.healing_enabled:
            return PolicyDecision(
                allowed=False,
                action=HealingAction.NONE,
                reason="Auto-healing is globally disabled in configuration.",
                dry_run=self.config.healing_dry_run,
                incident_id=incident_id,
                namespace=namespace,
                pod=pod,
                risk_level=risk_level,
                risk_score=risk_score,
            )

        # 2. Risk level check (HIGH risk only in Phase 20)
        if self.config.healing_require_high_risk and risk_level != "HIGH":
            return PolicyDecision(
                allowed=False,
                action=HealingAction.NONE,
                reason=f"Risk level '{risk_level}' does not meet required 'HIGH' risk threshold.",
                dry_run=self.config.healing_dry_run,
                incident_id=incident_id,
                namespace=namespace,
                pod=pod,
                risk_level=risk_level,
                risk_score=risk_score,
            )

        # 3. Excluded namespace check
        if namespace in self.config.healing_excluded_namespaces:
            return PolicyDecision(
                allowed=False,
                action=HealingAction.NONE,
                reason=f"Target namespace '{namespace}' is in excluded namespaces list.",
                dry_run=self.config.healing_dry_run,
                incident_id=incident_id,
                namespace=namespace,
                pod=pod,
                risk_level=risk_level,
                risk_score=risk_score,
            )

        # 4. Excluded workload check
        for excluded_wl in self.config.healing_excluded_workloads:
            if excluded_wl and excluded_wl in pod:
                return PolicyDecision(
                    allowed=False,
                    action=HealingAction.NONE,
                    reason=f"Pod '{pod}' matches excluded workload pattern '{excluded_wl}'.",
                    dry_run=self.config.healing_dry_run,
                    incident_id=incident_id,
                    namespace=namespace,
                    pod=pod,
                    risk_level=risk_level,
                    risk_score=risk_score,
                )

        # 5. Minimum incident age check
        now = time.time()
        incident_age = now - incident_created_at
        if incident_age < self.config.healing_min_incident_age_seconds:
            return PolicyDecision(
                allowed=False,
                action=HealingAction.NONE,
                reason=f"Incident age ({incident_age:.1f}s) is below minimum threshold ({self.config.healing_min_incident_age_seconds}s).",
                dry_run=self.config.healing_dry_run,
                incident_id=incident_id,
                namespace=namespace,
                pod=pod,
                risk_level=risk_level,
                risk_score=risk_score,
            )

        # 6. Action allowlist check
        if "restart" not in self.config.healing_allowed_actions:
            return PolicyDecision(
                allowed=False,
                action=HealingAction.NONE,
                reason="Action 'restart' is not in allowedActions configuration list.",
                dry_run=self.config.healing_dry_run,
                incident_id=incident_id,
                namespace=namespace,
                pod=pod,
                risk_level=risk_level,
                risk_score=risk_score,
            )

        # 7. Ongoing execution check
        if active_attempt_running:
            return PolicyDecision(
                allowed=False,
                action=HealingAction.NONE,
                reason="Incident currently has an active healing attempt in progress.",
                dry_run=self.config.healing_dry_run,
                incident_id=incident_id,
                namespace=namespace,
                pod=pod,
                risk_level=risk_level,
                risk_score=risk_score,
            )

        # 8. Cooldown check
        if last_action_timestamp is not None:
            time_since_last = now - last_action_timestamp
            if time_since_last < self.config.healing_cooldown_seconds:
                return PolicyDecision(
                    allowed=False,
                    action=HealingAction.NONE,
                    reason=f"Cooldown active ({time_since_last:.1f}s elapsed < {self.config.healing_cooldown_seconds}s required).",
                    dry_run=self.config.healing_dry_run,
                    incident_id=incident_id,
                    namespace=namespace,
                    pod=pod,
                    risk_level=risk_level,
                    risk_score=risk_score,
                )

        # 9. Hourly limit check
        if hourly_action_count >= self.config.healing_max_actions_per_hour:
            return PolicyDecision(
                allowed=False,
                action=HealingAction.NONE,
                reason=f"Hourly action limit reached ({hourly_action_count}/{self.config.healing_max_actions_per_hour}).",
                dry_run=self.config.healing_dry_run,
                incident_id=incident_id,
                namespace=namespace,
                pod=pod,
                risk_level=risk_level,
                risk_score=risk_score,
            )

        # Approved!
        return PolicyDecision(
            allowed=True,
            action=HealingAction.RESTART_POD,
            reason="All policy safety conditions satisfied for pod restart.",
            dry_run=self.config.healing_dry_run,
            incident_id=incident_id,
            namespace=namespace,
            pod=pod,
            risk_level=risk_level,
            risk_score=risk_score,
        )
