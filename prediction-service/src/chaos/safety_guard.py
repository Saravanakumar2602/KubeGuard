"""Chaos Engineering Safety Guard for KubeGuard AI.

Ensures all failure injection operations are strictly bounded, isolated, and executed
only within authorized test environments (e.g., kubeguard-chaos-e2e).
"""

from __future__ import annotations

import os
import logging
from typing import Dict, Any, Optional

logger = logging.getLogger("kubeguard-chaos-safety-guard")

ALLOWED_CHAOS_ENVIRONMENTS = {"kubeguard-chaos-e2e", "test", "pytest", "local-chaos"}


class ChaosSafetyViolationError(Exception):
    """Raised when a chaos experiment is attempted outside authorized test environments."""
    pass


class ChaosSafetyGuard:
    """Safety guard enforcing execution boundaries for fault injection experiments."""

    def __init__(self, target_environment: Optional[str] = None) -> None:
        self.target_environment = target_environment or os.environ.get("KUBEGUARD_ENV", "pytest")

    def verify_execution_safety(self, scenario_id: str, action_name: str) -> bool:
        """Verify if current execution context is safe for destructive fault injection."""
        env = os.environ.get("KUBEGUARD_ENV", self.target_environment).lower()

        # Check if environment is explicitly permitted for chaos testing
        if env not in ALLOWED_CHAOS_ENVIRONMENTS and not os.environ.get("PYTEST_CURRENT_TEST"):
            err_msg = (
                f"CHAOS SAFETY VIOLATION: Refusing to execute fault injection '{action_name}' "
                f"for scenario '{scenario_id}' in environment '{env}'. "
                f"Chaos experiments must run strictly in one of {sorted(list(ALLOWED_CHAOS_ENVIRONMENTS))}."
            )
            logger.critical(err_msg)
            raise ChaosSafetyViolationError(err_msg)

        logger.info(f"CHAOS SAFETY APPROVED: [{scenario_id}] Executing action '{action_name}' in '{env}' environment.")
        return True
