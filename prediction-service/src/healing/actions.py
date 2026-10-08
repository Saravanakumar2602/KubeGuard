"""Supported auto-healing remediation actions and action abstraction contracts."""

from __future__ import annotations

from enum import Enum
from dataclasses import dataclass
from typing import Optional, Dict, Any


class HealingAction(str, Enum):
    """Enumeration of supported KubeGuard remediation actions."""

    RESTART_POD = "restart"
    ROLLOUT_RESTART = "rollout_restart"
    POD_EVICT = "pod_evict"
    WEBHOOK = "webhook"
    NONE = "none"

    @classmethod
    def from_str(cls, val: str) -> "HealingAction":
        val_clean = val.strip().lower()
        for member in cls:
            if member.value == val_clean or member.name.lower() == val_clean:
                return member
        return cls.NONE


@dataclass
class ActionResult:
    """Standard outcome container for a executed remediation action."""

    success: bool
    action: HealingAction
    namespace: str
    target_name: str
    target_kind: str  # "Pod" or "Deployment"
    message: str
    error_message: str = ""
    metadata: Optional[Dict[str, Any]] = None

    def __bool__(self) -> bool:
        return self.success
