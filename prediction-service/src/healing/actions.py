"""Supported auto-healing remediation actions."""

from enum import Enum


class HealingAction(str, Enum):
    """Enumeration of supported KubeGuard remediation actions."""

    RESTART_POD = "restart"
    NONE = "none"

    @classmethod
    def from_str(cls, val: str) -> "HealingAction":
        val_clean = val.strip().lower()
        for member in cls:
            if member.value == val_clean or member.name.lower() == val_clean:
                return member
        return cls.NONE
