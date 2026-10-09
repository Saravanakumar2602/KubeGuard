"""Fleet API Authorization and Per-Cluster Credential Management."""

from __future__ import annotations

import os
import secrets
import hashlib
import logging
from typing import Optional, Dict, Any

logger = logging.getLogger("kubeguard-fleet-auth")


class FleetAuthorizer:
    """Authorization manager for verifying Fleet Hub credentials and agent roles."""

    def __init__(self, global_fleet_token: str = "") -> None:
        self.global_fleet_token = global_fleet_token

    def verify_token(self, token: Optional[str], required_role: str = "cluster_agent") -> bool:
        """Verify bearer token against global fleet token using constant-time comparison."""
        if not self.global_fleet_token:
            # If fleet auth token is unconfigured, allow requests (or default to API auth mode)
            return True

        if not token:
            return False

        return secrets.compare_digest(token, self.global_fleet_token)

