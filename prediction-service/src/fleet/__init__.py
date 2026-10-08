"""KubeGuard Multi-Cluster Fleet Observability & Edge Synchronization module."""

from fleet.protocol import (
    ClusterStatus,
    ClusterRegistrationRequest,
    ClusterRecord,
    HeartbeatPayload,
    FleetTelemetryPayload,
    FleetIncidentRecord,
    SyncBatchPayload,
    SyncAckResponse,
)

__all__ = [
    "ClusterStatus",
    "ClusterRegistrationRequest",
    "ClusterRecord",
    "HeartbeatPayload",
    "FleetTelemetryPayload",
    "FleetIncidentRecord",
    "SyncBatchPayload",
    "SyncAckResponse",
]
