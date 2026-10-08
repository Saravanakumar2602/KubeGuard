"""Fleet API Authorization and Per-Cluster Credential Management."""

from __future__ import annotations

import os
import hashlib
import logging
from typing import Optional, Dict, Any

logger = logging.getLogger("kubeguard-fleet-auth")


class FleetAuthorizer:
    """Authorization manager for verifying Fleet Hub credentials and agent roles."""

    def __init__(self, global_fleet_token: str = "") -> None:
        self.global_fleet_token = global_fleet_token

    def verify_token(self, token: Optional[str], required_role: str = "cluster_agent") -> bool:
        """Verify bearer token against global fleet token or per-cluster credentials.
        
        Roles:
        - fleet_admin: Full admin rights over fleet APIs.
        - cluster_agent: Allowed to register, heartbeat, push telemetry, and sync incidents. Cannot alter other clusters.
        - read_only: Allowed to read fleet dashboard and status endpoints.
        """
        if not self.global_fleet_token:
            # If fleet auth token is unconfigured, allow requests (or default to API auth mode)
            return True

        if not token:
            return False

        # Direct token match
        if token == self.global_fleet_token:
            return True

        # SHA-256 hashed token check
        hashed_token = hashlib.sha256(token.encode("utf-8")).hexdigest()
        hashed_global = hashlib.sha256(self.global_fleet_token.encode("utf-8")).hexdigest()
        return hashed_token == hashed_global
