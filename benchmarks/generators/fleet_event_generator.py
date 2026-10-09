"""Synthetic multi-cluster fleet telemetry and heartbeat generator for scaling benchmarks."""

from __future__ import annotations

import random
import time
from typing import List, Dict, Any


class SyntheticFleetEventGenerator:
    """Generates synthetic cluster heartbeats and telemetry event sync batches for fleet benchmarks (1 to 50 clusters)."""

    def __init__(self, cluster_count: int = 10, events_per_batch: int = 100, seed: int = 42) -> None:
        self.cluster_count = cluster_count
        self.events_per_batch = events_per_batch
        self.seed = seed
        random.seed(seed)

    def generate_clusters(self) -> List[Dict[str, Any]]:
        """Generate synthetic cluster registration records."""
        clusters = []
        regions = ["us-east-1", "us-west-2", "eu-central-1", "ap-south-1"]
        for i in range(self.cluster_count):
            cid = f"cluster-{i:03d}"
            clusters.append({
                "cluster_id": cid,
                "cluster_name": f"edge-node-{i:03d}",
                "region": regions[i % len(regions)],
                "environment": "production",
                "role": "agent",
            })
        return clusters

    def generate_sync_batch(self, cluster_id: str, seq_start: int = 1) -> Dict[str, Any]:
        """Generate a single sync payload batch containing incidents and heartbeat status."""
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        events = []
        for j in range(self.events_per_batch):
            events.append({
                "event_id": f"{cluster_id}-evt-{seq_start + j}",
                "sequence_id": seq_start + j,
                "event_type": "pod_risk_calculated",
                "namespace": "demo",
                "pod": f"pod-{j:04d}",
                "risk_score": random.randint(10, 95),
                "timestamp": now_iso,
            })

        return {
            "cluster_id": cluster_id,
            "timestamp": now_iso,
            "sequence_start": seq_start,
            "sequence_end": seq_start + self.events_per_batch - 1,
            "events": events,
        }
