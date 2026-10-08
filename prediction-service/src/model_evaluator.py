"""Unsupervised Model Evaluator for KubeGuard AI.

Evaluates candidate models against active baseline models using distribution stability
and prediction agreement metrics suitable for unsupervised Isolation Forest estimators.
"""

from __future__ import annotations

import time
import uuid
import json
import logging
from dataclasses import dataclass, asdict
from typing import List, Optional, Dict, Any, Tuple
from sklearn.ensemble import IsolationForest

logger = logging.getLogger("kubeguard-model-evaluator")


@dataclass
class EvaluationRecord:
    """Dataclass holding complete model evaluation metrics and outcome."""

    evaluation_id: str
    model_version: int
    baseline_model_version: Optional[int]
    evaluation_window_seconds: float
    sample_count: int
    anomaly_rate_candidate: float
    anomaly_rate_baseline: Optional[float]
    anomaly_disagreement_rate: Optional[float]
    score_distribution_delta: Optional[float]
    result: str  # "PASS" or "FAIL"
    evaluated_at: float
    details: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        res = asdict(self)
        res["details_json"] = json.dumps(self.details)
        return res


class ModelEvaluator:
    """Evaluates candidate Isolation Forest model artifacts against active baseline models."""

    def __init__(
        self,
        max_anomaly_rate_delta: float = 0.15,
        max_disagreement_rate: float = 0.30,
        min_evaluation_samples: int = 5,
    ) -> None:
        self.max_anomaly_rate_delta = max_anomaly_rate_delta
        self.max_disagreement_rate = max_disagreement_rate
        self.min_evaluation_samples = min_evaluation_samples

    def evaluate_candidate(
        self,
        candidate_model: IsolationForest,
        candidate_version: int,
        feature_vectors: List[List[float]],
        baseline_model: Optional[IsolationForest] = None,
        baseline_version: Optional[int] = None,
    ) -> EvaluationRecord:
        """Compare candidate model against active baseline model on identical feature vectors.

        Args:
            candidate_model: Candidate IsolationForest model object.
            candidate_version: Version number of candidate model.
            feature_vectors: List of 11-element numerical feature vectors.
            baseline_model: Currently ACTIVE baseline model object (optional).
            baseline_version: Version number of baseline active model (optional).

        Returns:
            EvaluationRecord containing comparison metrics and PASS/FAIL result.
        """
        eval_id = f"eval-{uuid.uuid4().hex[:12]}"
        now = time.time()
        sample_count = len(feature_vectors)

        if sample_count < self.min_evaluation_samples:
            return EvaluationRecord(
                evaluation_id=eval_id,
                model_version=candidate_version,
                baseline_model_version=baseline_version,
                evaluation_window_seconds=0.0,
                sample_count=sample_count,
                anomaly_rate_candidate=0.0,
                anomaly_rate_baseline=None,
                anomaly_disagreement_rate=None,
                score_distribution_delta=None,
                result="FAIL",
                evaluated_at=now,
                details={
                    "reason": f"Insufficient evaluation samples ({sample_count} < required {self.min_evaluation_samples})."
                },
            )

        # 1. Candidate model predictions & raw anomaly scores
        cand_preds = candidate_model.predict(feature_vectors)  # -1 = anomaly, 1 = normal
        cand_anomalies = sum(1 for p in cand_preds if p == -1)
        cand_rate = cand_anomalies / sample_count
        cand_scores = candidate_model.score_samples(feature_vectors)

        # 2. Baseline model evaluation if available
        base_rate: Optional[float] = None
        disagreement_rate: Optional[float] = None
        score_delta: Optional[float] = None

        if baseline_model is not None:
            base_preds = baseline_model.predict(feature_vectors)
            base_anomalies = sum(1 for p in base_preds if p == -1)
            base_rate = base_anomalies / sample_count
            base_scores = baseline_model.score_samples(feature_vectors)

            # Disagreement count
            disagreements = sum(1 for cp, bp in zip(cand_preds, base_preds) if cp != bp)
            disagreement_rate = disagreements / sample_count

            # Score distribution delta (mean absolute difference in raw scores)
            score_diffs = [abs(cs - bs) for cs, bs in zip(cand_scores, base_scores)]
            score_delta = sum(score_diffs) / sample_count

        # 3. Governance Policy Checks
        pass_gate = True
        failure_reasons = []

        # Check candidate anomaly rate is realistic (not > 50% anomalies unless extreme)
        if cand_rate > 0.50:
            pass_gate = False
            failure_reasons.append(f"Candidate anomaly rate too high ({cand_rate:.2%} > 50.00%).")

        if base_rate is not None and disagreement_rate is not None:
            rate_delta = abs(cand_rate - base_rate)
            if rate_delta > self.max_anomaly_rate_delta:
                pass_gate = False
                failure_reasons.append(
                    f"Anomaly rate delta ({rate_delta:.2%}) exceeds allowed max ({self.max_anomaly_rate_delta:.2%})."
                )

            if disagreement_rate > self.max_disagreement_rate:
                pass_gate = False
                failure_reasons.append(
                    f"Prediction disagreement rate ({disagreement_rate:.2%}) exceeds allowed max ({self.max_disagreement_rate:.2%})."
                )

        result_str = "PASS" if pass_gate else "FAIL"
        reason_str = "All governance evaluation gates passed." if pass_gate else "; ".join(failure_reasons)

        logger.info(
            f"Evaluated candidate v{candidate_version} vs baseline v{baseline_version}: "
            f"result={result_str}, cand_rate={cand_rate:.2%}, base_rate={base_rate}, disagreement={disagreement_rate}"
        )

        return EvaluationRecord(
            evaluation_id=eval_id,
            model_version=candidate_version,
            baseline_model_version=baseline_version,
            evaluation_window_seconds=3600.0,
            sample_count=sample_count,
            anomaly_rate_candidate=round(cand_rate, 4),
            anomaly_rate_baseline=round(base_rate, 4) if base_rate is not None else None,
            anomaly_disagreement_rate=round(disagreement_rate, 4) if disagreement_rate is not None else None,
            score_distribution_delta=round(score_delta, 4) if score_delta is not None else None,
            result=result_str,
            evaluated_at=now,
            details={"reason": reason_str, "failure_reasons": failure_reasons},
        )
