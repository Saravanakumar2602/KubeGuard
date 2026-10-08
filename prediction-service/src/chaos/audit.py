"""Chaos Experiment Audit Trail and Measurement Logger."""

from __future__ import annotations

import time
import json
import logging
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, asdict

logger = logging.getLogger("kubeguard-chaos-audit")


@dataclass
class ChaosRunRecord:
    chaos_run_id: str
    scenario_id: str
    severity_level: str  # LEVEL_1, LEVEL_2, LEVEL_3, LEVEL_4, LEVEL_5
    target_component: str
    start_time: float
    failure_injected_at: float
    recovery_detected_at: Optional[float]
    detection_latency_ms: float
    recovery_latency_ms: float
    result: str  # PASSED, FAILED, INVARIANTS_VERIFIED
    invariants_verified: List[str]
    details: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ChaosAuditTrail:
    """Records and analyzes chaos experiment trajectories and recovery metrics."""

    def __init__(self) -> None:
        self.records: List[ChaosRunRecord] = []

    def record_experiment(
        self,
        chaos_run_id: str,
        scenario_id: str,
        severity_level: str,
        target_component: str,
        start_time: float,
        failure_injected_at: float,
        recovery_detected_at: Optional[float],
        result: str,
        invariants_verified: List[str],
        details: Optional[Dict[str, Any]] = None,
    ) -> ChaosRunRecord:
        rec_lat = ((recovery_detected_at - failure_injected_at) * 1000.0) if recovery_detected_at else 0.0
        det_lat = ((failure_injected_at - start_time) * 1000.0)

        record = ChaosRunRecord(
            chaos_run_id=chaos_run_id,
            scenario_id=scenario_id,
            severity_level=severity_level,
            target_component=target_component,
            start_time=start_time,
            failure_injected_at=failure_injected_at,
            recovery_detected_at=recovery_detected_at,
            detection_latency_ms=round(det_lat, 2),
            recovery_latency_ms=round(rec_lat, 2),
            result=result,
            invariants_verified=invariants_verified,
            details=details or {},
        )
        self.records.append(record)
        logger.info(
            f"CHAOS EXPERIMENT [{scenario_id}:{severity_level}] Result: {result} | "
            f"Recovery Latency: {record.recovery_latency_ms}ms | Invariants Passed: {len(invariants_verified)}"
        )
        return record

    def get_summary(self) -> Dict[str, Any]:
        total = len(self.records)
        passed = len([r for r in self.records if r.result in ("PASSED", "INVARIANTS_VERIFIED")])
        failed = total - passed

        avg_recovery = sum(r.recovery_latency_ms for r in self.records) / total if total > 0 else 0.0

        return {
            "total_experiments": total,
            "passed": passed,
            "failed": failed,
            "average_recovery_latency_ms": round(avg_recovery, 2),
            "severity_distribution": {
                lvl: len([r for r in self.records if r.severity_level == lvl])
                for lvl in ["LEVEL_1", "LEVEL_2", "LEVEL_3", "LEVEL_4", "LEVEL_5"]
            },
        }
