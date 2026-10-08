"""Policy engine for auto-healing decision checks and action selection."""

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


class ActionSelector:
    """Selects the least disruptive valid remediation action based on context and allowlist."""

    def select_action(
        self,
        pod: str = "",
        recommendation: str = "",
        allowed_actions: Optional[List[str]] = None,
        requested_action: Optional[HealingAction] = None,
        risk_level: str = "",
        workload: str = "",
        target_kind: str = "",
        preferred_action: str = "",
        **kwargs,
    ) -> HealingAction:
        allowed = [a.lower().strip() for a in (allowed_actions or ["restart"])]

        if requested_action and requested_action != HealingAction.NONE:
            req_val = requested_action.value.lower() if isinstance(requested_action, HealingAction) else str(requested_action).lower()
            if req_val in allowed:
                return requested_action
            return HealingAction.NONE

        pref = (preferred_action or kwargs.get("preferred_action", "")).lower()
        if pref:
            if ("evict" in pref or "pod_evict" in pref) and ("pod_evict" in allowed or "podevict" in allowed or "evict" in allowed):
                return HealingAction.POD_EVICT
            if ("rollout" in pref or "rollout_restart" in pref) and ("rollout_restart" in allowed or "rolloutrestart" in allowed):
                return HealingAction.ROLLOUT_RESTART
            if ("restart" in pref) and ("restart" in allowed):
                return HealingAction.RESTART_POD
            if ("webhook" in pref) and ("webhook" in allowed):
                return HealingAction.WEBHOOK

        rec_lower = (recommendation or "").lower()

        if ("rollout_restart" in allowed or "rolloutrestart" in allowed) and (
            "rollout" in rec_lower or "deployment" in rec_lower or target_kind.lower() == "deployment"
        ):
            return HealingAction.ROLLOUT_RESTART

        if ("pod_evict" in allowed or "podevict" in allowed or "evict" in allowed) and (
            "evict" in rec_lower or target_kind.lower() in ("podevict", "pod_evict")
        ):
            return HealingAction.POD_EVICT

        if ("webhook" in allowed) and ("webhook" in rec_lower or "http" in rec_lower or target_kind.lower() == "webhook"):
            return HealingAction.WEBHOOK

        if "restart" in allowed:
            return HealingAction.RESTART_POD

        if "rollout_restart" in allowed or "rolloutrestart" in allowed:
            return HealingAction.ROLLOUT_RESTART

        if "pod_evict" in allowed or "podevict" in allowed or "evict" in allowed:
            return HealingAction.POD_EVICT

        if "webhook" in allowed:
            return HealingAction.WEBHOOK

        return HealingAction.NONE


class HealingPolicy:
    """Evaluates safety rules and constraints before permitting remediation actions."""

    def __init__(self, config: KubeGuardConfig) -> None:
        self.config = config
        self.selector = ActionSelector()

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
        recommendation: str = "",
        requested_action: Optional[HealingAction] = None,
        workload: str = "",
        target_kind: str = "",
        preferred_action: str = "",
        **kwargs,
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

        # 2. Risk level check (HIGH risk requirement)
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

        # 6. Action Selection & Allowlist Check
        selected_action = self.selector.select_action(
            pod=pod,
            recommendation=recommendation,
            allowed_actions=self.config.healing_allowed_actions,
            requested_action=requested_action,
            workload=workload,
            target_kind=target_kind,
            preferred_action=preferred_action,
        )

        if selected_action == HealingAction.NONE:
            return PolicyDecision(
                allowed=False,
                action=HealingAction.NONE,
                reason="No configured action in allowedActions configuration list is valid.",
                dry_run=self.config.healing_dry_run,
                incident_id=incident_id,
                namespace=namespace,
                pod=pod,
                risk_level=risk_level,
                risk_score=risk_score,
            )

        if selected_action == HealingAction.WEBHOOK and not self.config.webhook_enabled:
            return PolicyDecision(
                allowed=False,
                action=HealingAction.NONE,
                reason="Custom Webhook remediation is not enabled in configuration (webhook_enabled=false).",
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
            action=selected_action,
            reason=f"All policy safety conditions satisfied for {selected_action.value}.",
            dry_run=self.config.healing_dry_run,
            incident_id=incident_id,
            namespace=namespace,
            pod=pod,
            risk_level=risk_level,
            risk_score=risk_score,
        )
