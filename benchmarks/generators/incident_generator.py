"""Synthetic incident and alert payload generator for KubeGuard pipeline benchmarks."""

from __future__ import annotations

import random
import time
from typing import List, Dict, Any


class SyntheticIncidentGenerator:
    """Generates synthetic incident contexts, signals, and timeline events for database & correlation benchmarks."""

    def __init__(self, incident_count: int = 100, seed: int = 42) -> None:
        self.incident_count = incident_count
        self.seed = seed
        random.seed(seed)

    def generate_incidents(self) -> List[Dict[str, Any]]:
        """Generate a list of synthetic incident records with signals and timeline events."""
        incidents = []
        statuses = ["active", "resolved", "investigating"]
        risk_levels = ["LOW", "MEDIUM", "HIGH"]
        now = time.time()

        for i in range(self.incident_count):
            inc_id = f"demo/pod-{i:04d}/{1000 + i}"
            risk_lvl = risk_levels[i % len(risk_levels)]
            status = statuses[i % len(statuses)]
            score = 85 if risk_lvl == "HIGH" else (50 if risk_lvl == "MEDIUM" else 20)

            incidents.append({
                "incident_id": inc_id,
                "namespace": "demo",
                "pod": f"pod-{i:04d}",
                "status": status,
                "risk_level": risk_lvl,
                "risk_score": score,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - (i * 60))),
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
                "signals": [
                    {
                        "signal_name": "cpu_spike",
                        "severity": risk_lvl,
                        "value": "0.85 cores",
                        "description": "CPU usage spike detected above threshold.",
                    }
                ],
                "timeline": [
                    {
                        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - (i * 60))),
                        "event_type": "incident_created",
                        "description": "Synthetic incident created for benchmark.",
                    }
                ],
                "recommendation": "Investigate CPU allocation and scale resources.",
            })
        return incidents
