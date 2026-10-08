"""Data models and serialization protocols for KubeGuard Multi-Cluster Fleet Observability."""

from __future__ import annotations

import time
from enum import Enum
from dataclasses import dataclass, asdict, field
from typing import Dict, Any, List, Optional

CURRENT_FLEET_SCHEMA_VERSION = 1


class ClusterStatus(str, Enum):
    ONLINE = "ONLINE"
    DEGRADED = "DEGRADED"
    OFFLINE = "OFFLINE"
    DISABLED = "DISABLED"
    UNKNOWN = "UNKNOWN"


@dataclass
class ClusterRegistrationRequest:
    cluster_id: str
    cluster_name: str
    region: str = "ap-south-1"
    environment: str = "production"
    kubernetes_version: str = "v1.28.0"
    kubeguard_version: str = "0.1.6"
    capabilities: List[str] = field(default_factory=lambda: ["telemetry", "incidents", "model_eval"])

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ClusterRecord:
    cluster_id: str
    cluster_name: str
    region: str
    environment: str
    kubernetes_version: str
    kubeguard_version: str
    status: str
    last_seen: float
    registered_at: float
    agent_version: str = "0.1.6"
    capabilities: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class HeartbeatPayload:
    cluster_id: str
    timestamp: float = field(default_factory=time.time)
    agent_version: str = "0.1.6"
    kubernetes_version: str = "v1.28.0"
    health_status: str = "HEALTHY"
    sync_sequence: int = 0
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FleetTelemetryPayload:
    cluster_id: str
    timestamp: float
    schema_version: int = CURRENT_FLEET_SCHEMA_VERSION
    cpu_health: float = 100.0
    memory_health: float = 100.0
    restart_count: int = 0
    anomaly_count: int = 0
    incident_count: int = 0
    risk_distribution: Dict[str, int] = field(default_factory=lambda: {"LOW": 0, "MEDIUM": 0, "HIGH": 0})
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FleetIncidentRecord:
    cluster_id: str
    local_incident_id: str
    namespace: str
    workload: str
    risk_level: str
    risk_score: int
    first_seen: float
    last_seen: float
    status: str
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SyncBatchPayload:
    cluster_id: str
    batch_sequence: int
    sent_at: float = field(default_factory=time.time)
    incidents: List[Dict[str, Any]] = field(default_factory=list)
    telemetry: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SyncAckResponse:
    cluster_id: str
    acknowledged_sequence: int
    received_at: float = field(default_factory=time.time)
    status: str = "SUCCESS"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
