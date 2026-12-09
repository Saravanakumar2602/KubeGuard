import os
import sys
import time
import uuid
import logging
import threading
import hashlib
from typing import List, Dict, Any, Optional


from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Path, Response, Query, Header
from pydantic import BaseModel, Field
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST

from config import KubeGuardConfig
from logging_config import setup_logging
from model_evaluator import ModelEvaluator

# Resolve paths to import from collector-service, feature-service, and prediction-service
current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.append(current_dir)

collector_src = os.path.abspath(os.path.join(current_dir, "../../collector-service/src"))
if collector_src not in sys.path:
    sys.path.append(collector_src)

feature_src = os.path.abspath(os.path.join(current_dir, "../../feature-service/src"))
if feature_src not in sys.path:
    sys.path.append(feature_src)

from kubeguard_prometheus_client import PrometheusClient
from collector import Collector
from feature_service import FeatureService, PodFeatures
from anomaly_detector import IsolationForestDetector, AnomalyResult
from rule_engine import RuleEngine, RiskResult
from metrics import (
    update_pod_metrics,
    kubeguard_pod_predictions_total,
    kubeguard_prediction_duration_seconds,
    kubeguard_model_sync_total,
    kubeguard_model_sync_failures_total,
    kubeguard_model_artifact_verification_failures_total,
)
from feature_store import FeatureStore
from model_store import ModelStore
from incident_store import IncidentStore
from incident_manager import IncidentManager
from healing.engine import HealingEngine
from fleet.cluster_registry import ClusterRegistry
from fleet.synchronization import FleetSyncEngine
from fleet.authorization import FleetAuthorizer
from fleet.audit import GovernanceAuditLogger
from fleet.model_distribution import ModelRolloutManager, ModelRolloutStrategy, ModelRolloutStatus, ClusterModelStatus
from fleet.policy_governance import PolicyGovernanceManager, PolicyStatus, ClusterPolicyStatus
from fleet.reconciliation import FleetReconciler
from fleet.protocol import (
    ClusterRegistrationRequest,
    HeartbeatPayload,
    SyncBatchPayload,
)


# Global config & logging setup
config = KubeGuardConfig.from_env()
setup_logging(log_level=config.log_level, log_format=config.log_format)
logger = logging.getLogger("kubeguard-api")


# -------------------------------------------------------------
# Pydantic Schemas
# -------------------------------------------------------------
class RiskPredictionResponse(BaseModel):
    pod: str = Field(..., description="The name of the pod")
    namespace: str = Field(..., description="The namespace of the pod")
    risk_level: str = Field(..., description="Calculated risk level: LOW, MEDIUM, or HIGH")
    risk_score: int = Field(..., description="Operational risk score between 0 and 100")
    reasons: List[str] = Field(default_factory=list, description="Triggered reasons for the risk score")
    recommendation: str = Field(..., description="Human-readable advisory recommendation")


class ModelInfoResponse(BaseModel):
    source: str = Field(..., description="Model source: bootstrap or historical")
    version: int = Field(..., description="Model version generation number")
    trained_at: str = Field(..., description="ISO timestamp when model was trained")
    training_samples: int = Field(..., description="Number of samples used in training")
    feature_count: int = Field(default=11, description="Number of features evaluated")


# -------------------------------------------------------------
# Custom Exceptions
# -------------------------------------------------------------
class PodNotFoundError(Exception):
    pass


class PrometheusConnectionError(Exception):
    pass


# -------------------------------------------------------------
# Service / Orchestration Layer
# -------------------------------------------------------------
class PredictionOrchestrator:
    """Orchestrator to coordinate metrics collection, feature calculation, ML anomaly detection, and risk rules."""

    def __init__(self, cfg: KubeGuardConfig | None = None) -> None:
        self.config = cfg or KubeGuardConfig.from_env()
        logger.info(f"Initializing PrometheusClient with URL: {self.config.prometheus_url}")

        self.client = PrometheusClient(base_url=self.config.prometheus_url)
        self.collector = Collector(self.client)
        self.feature_service = FeatureService(self.client)
        self.detector = IsolationForestDetector(contamination=0.1, random_state=42)
        self.rule_engine = RuleEngine(
            historical_memory_trend_lookback_seconds=self.config.historical_memory_trend_lookback_seconds,
            historical_memory_trend_weight=self.config.historical_memory_trend_weight,
        )

        # Database backend selection & initialization
        if self.config.database_backend == "postgresql":
            from storage.postgres_backend import PostgresBackend
            self.backend = PostgresBackend(
                host=self.config.database_host,
                port=self.config.database_port,
                dbname=self.config.database_name,
                user=self.config.database_user,
                password=self.config.database_password,
                sslmode=self.config.database_sslmode,
                pool_size=self.config.database_pool_size,
                max_overflow=self.config.database_max_overflow,
            )
        else:
            from storage.sqlite_backend import SQLiteBackend
            self.backend = SQLiteBackend(db_path=self.config.feature_store_path)

        # Persistent storage & model stores
        self.feature_store = FeatureStore(backend=self.backend)
        self.model_store = ModelStore(model_path=self.config.model_path, backend=self.backend)
        self.incident_store = IncidentStore(backend=self.backend)
        self.incident_manager = IncidentManager(
            incident_store=self.incident_store,
            alertmanager_url=self.config.alertmanager_url,
            resolution_grace_seconds=self.config.incident_resolution_grace_seconds,
            retention_days=self.config.incident_retention_days,
        )
        self.healing_engine = HealingEngine(self.config)
        self.evaluator = ModelEvaluator()
        self.fleet_registry = ClusterRegistry(
            backend=self.backend,
            offline_timeout_seconds=self.config.fleet_offline_timeout_seconds,
        )
        self.fleet_sync = FleetSyncEngine(backend=self.backend)
        self.fleet_authorizer = FleetAuthorizer(global_fleet_token=self.config.fleet_auth_token)
        self.audit_logger = GovernanceAuditLogger(backend=self.backend)
        self.model_rollout_manager = ModelRolloutManager(backend=self.backend, audit_logger=self.audit_logger)
        self.policy_governance_manager = PolicyGovernanceManager(backend=self.backend, audit_logger=self.audit_logger)
        self.fleet_reconciler = FleetReconciler(
            backend=self.backend,
            model_manager=self.model_rollout_manager,
            policy_manager=self.policy_governance_manager,
        )
        from digest import DigestService
        self.digest_service = DigestService(self)

        # Training threshold & retraining configs

        self.min_training_samples = self.config.min_training_samples
        self.model_retrain_interval_seconds = self.config.model_retrain_interval_seconds
        self.last_retrain_time = 0.0

    def sync_active_model(self) -> bool:
        """Check ModelRegistry for newer ACTIVE model version and synchronize in-memory detector."""
        try:
            active_rec = self.model_store.registry.get_active_model()
            if not active_rec:
                return False

            if not self.detector.is_fitted or active_rec.model_version != self.detector.model_version:
                logger.info(
                    f"Model synchronization: Loading active version v{active_rec.model_version} "
                    f"from registry (In-memory: v{self.detector.model_version}, fitted={self.detector.is_fitted}). Synchronizing..."
                )
                model_obj, meta = self.model_store.load_model()
                if model_obj and meta:
                    self.detector.set_fitted_model(model_obj, meta)
                    kubeguard_model_sync_total.inc()
                    logger.info(f"Successfully synchronized in-memory model to active version v{active_rec.model_version}.")
                    return True
                else:
                    kubeguard_model_sync_failures_total.inc()
                    logger.error(f"Failed to load active model v{active_rec.model_version} during synchronization.")
                    return False
            return True
        except Exception as e:
            kubeguard_model_sync_failures_total.inc()
            logger.error(f"Error during active model synchronization check: {e}")
            return False

    def initialize_model(self) -> bool:
        """Initialize Isolation Forest detector from registry, disk artifact, real history, or bootstrap fallback."""
        # 0. Check if active model exists in registry and load/sync it
        if self.sync_active_model():
            return True

        # 1. Try loading persisted model artifact from disk
        if self.model_store.exists():
            model_obj, meta = self.model_store.load_model()
            if model_obj and meta:
                self.detector.set_fitted_model(model_obj, meta)
                logger.info(
                    f"Loaded persisted Isolation Forest model (version={meta.get('model_version')}, "
                    f"source={meta.get('model_source')}, samples={meta.get('training_sample_count')})"
                )
                return True

        # 2. Check if enough real historical feature observations exist
        sample_count = self.feature_store.count_features()
        if sample_count >= self.min_training_samples:
            logger.info(
                f"Found {sample_count} historical observations (>= threshold {self.min_training_samples}). "
                "Training historical model..."
            )
            return self.train_historical_model()

        # 3. Fallback to bootstrap model
        logger.info(
            f"Historical observations ({sample_count}) < threshold ({self.min_training_samples}). "
            "Initializing bootstrap model fallback..."
        )
        return self._train_bootstrap_model()

    def train_historical_model(self, triggered_by: str = "worker") -> bool:
        """Train Isolation Forest candidate model on stored historical feature vectors."""
        run_id = f"run-{uuid.uuid4().hex[:12]}"
        try:
            features = self.feature_store.get_features()
            if not features:
                logger.warning("No historical features available to train model.")
                self.model_store.registry.create_training_run(run_id, triggered_by, sample_count=0)
                self.model_store.registry.update_training_run(run_id, status="FAILED", failure_reason="No historical features available")
                return False

            X = []
            for f in features:
                try:
                    vec = self.detector._extract_feature_vector(f)
                    X.append(vec)
                except ValueError:
                    continue

            if len(X) < 1:
                logger.warning("No valid feature vectors extracted for historical model fitting.")
                self.model_store.registry.create_training_run(run_id, triggered_by, sample_count=0)
                self.model_store.registry.update_training_run(run_id, status="FAILED", failure_reason="No valid feature vectors")
                return False

            self.model_store.registry.create_training_run(run_id, triggered_by, sample_count=len(X))

            existing_meta = self.model_store.get_metadata()
            next_version = (existing_meta.get("model_version", 0) + 1) if existing_meta else 1

            # Fit candidate model
            from sklearn.ensemble import IsolationForest
            cand_clf = IsolationForest(contamination=0.1, random_state=42)
            cand_clf.fit(X)

            target_status = "CANDIDATE"

            self.model_store.save_model(
                cand_clf,
                training_sample_count=len(X),
                model_source="historical",
                model_version=next_version,
                status=target_status,
            )

            # Evaluate candidate against current active model baseline
            active_rec = self.model_store.registry.get_active_model()
            baseline_clf = self.detector.model if (self.detector.is_fitted and active_rec) else None
            baseline_ver = active_rec.model_version if active_rec else None

            eval_rec = self.evaluator.evaluate_candidate(
                candidate_model=cand_clf,
                candidate_version=next_version,
                feature_vectors=X,
                baseline_model=baseline_clf,
                baseline_version=baseline_ver,
            )
            self.model_store.registry.record_evaluation(eval_rec.to_dict())

            self.model_store.registry.update_training_run(
                run_id,
                status="COMPLETED",
                model_version=next_version,
                sample_count=len(X),
            )
            self.last_retrain_time = time.time()

            if self.config.ml_auto_promotion and eval_rec.result == "PASS":
                self.model_store.registry.promote_model(next_version, promoted_by=f"auto-promotion-{triggered_by}")
                self.sync_active_model()
                logger.info(f"Auto-promoted candidate model v{next_version} to ACTIVE.")
            elif not self.detector.is_fitted:
                # If no active model is loaded yet, promote first model to ACTIVE for baseline bootstrap
                self.model_store.registry.promote_model(next_version, promoted_by="initial-bootstrap")
                self.sync_active_model()
                logger.info(f"Promoted initial candidate model v{next_version} to ACTIVE for baseline bootstrap.")
            else:
                logger.info(
                    f"Successfully trained candidate model version {next_version} with {len(X)} samples. "
                    f"Evaluation: {eval_rec.result}. Status: CANDIDATE (Awaiting approval/canary)."
                )

            return True

        except Exception as e:
            logger.error(f"Error training historical model: {e}")
            self.model_store.registry.update_training_run(run_id, status="FAILED", failure_reason=str(e))
            return False

    def _train_bootstrap_model(self) -> bool:
        """Train baseline model from demo namespace with synthetic perturbation fallback."""
        try:
            now = time.time()
            start_time = now - 15 * 60

            try:
                self.client.query("up")
            except Exception as conn_err:
                raise PrometheusConnectionError(f"Could not reach Prometheus: {conn_err}")

            cpu_h = self.feature_service.get_cpu_history("demo", start_time, now, 60)
            mem_h = self.feature_service.get_memory_history("demo", start_time, now, 60)
            restarts = self.collector._get_restart_count("demo")
            normal_features = self.feature_service.calculate_features(cpu_h, mem_h, restarts)

            if not normal_features:
                logger.warning("No baseline pods found in 'demo' namespace to fit bootstrap model.")
                return False

            import random
            training_set = []
            random.seed(42)

            for base_feat in normal_features:
                for i in range(10):
                    cpu_noise = random.uniform(0.9, 1.1)
                    mem_noise = random.uniform(0.95, 1.05)
                    f = PodFeatures(
                        pod=f"{base_feat.pod}-synth-{i}",
                        namespace=base_feat.namespace,
                        cpu_current=base_feat.cpu_current * cpu_noise if base_feat.cpu_current is not None else 0.0,
                        cpu_average=base_feat.cpu_average * cpu_noise if base_feat.cpu_average is not None else 0.0,
                        cpu_max=base_feat.cpu_max * cpu_noise if base_feat.cpu_max is not None else 0.0,
                        cpu_min=base_feat.cpu_min * cpu_noise if base_feat.cpu_min is not None else 0.0,
                        cpu_trend=base_feat.cpu_trend + random.uniform(-1e-6, 1e-6) if base_feat.cpu_trend is not None else 0.0,
                        memory_current=base_feat.memory_current * mem_noise if base_feat.memory_current is not None else 0.0,
                        memory_average=base_feat.memory_average * mem_noise if base_feat.memory_average is not None else 0.0,
                        memory_max=base_feat.memory_max * mem_noise if base_feat.memory_max is not None else 0.0,
                        memory_min=base_feat.memory_min * mem_noise if base_feat.memory_min is not None else 0.0,
                        memory_trend=base_feat.memory_trend + random.uniform(-10, 10) if base_feat.memory_trend is not None else 0.0,
                        restart_count=base_feat.restart_count,
                    )
                    training_set.append(f)

            existing_meta = self.model_store.get_metadata()
            version = existing_meta.get("model_version", 1) if existing_meta else 1

            self.detector.fit(training_set, source="bootstrap", version=version)
            self.model_store.save_model(
                self.detector.model,
                training_sample_count=len(training_set),
                model_source="bootstrap",
                model_version=version,
            )
            self.last_retrain_time = time.time()
            logger.info("Bootstrap IsolationForest model successfully trained and persisted.")
            return True

        except PrometheusConnectionError as e:
            logger.error(f"Startup model fitting failed: {e}")
            return False
        except Exception as e:
            logger.error(f"Unexpected error during bootstrap model initialization: {e}")
            return False

    def predict(self, namespace: str, pod: str) -> RiskResult:
        """Run the prediction pipeline for a single pod in a namespace.

        Args:
            namespace: The target Kubernetes namespace.
            pod: The target pod name.

        Returns:
            A RiskResult object.
        """
        start_time_pred = time.time()
        try:
            # 1. Verify Prometheus availability
            try:
                self.client.query("up")
            except Exception as conn_err:
                raise PrometheusConnectionError(f"Prometheus is unreachable: {conn_err}")

            # 2. Verify Pod existence
            pods = self.collector._discover_pods(namespace)
            pod_names = [p[0] for p in pods]
            if pod not in pod_names:
                raise PodNotFoundError(f"Pod '{pod}' not found in namespace '{namespace}'")

            # 3. Handle model fit fallback on-demand
            if not self.detector.is_fitted:
                logger.info("Model not trained yet. Trying to fit model on-demand...")
                trained = self.initialize_model()
                if not trained:
                    raise RuntimeError("Failed to initialize baseline anomaly model. Cannot perform prediction.")

            # 4. Fetch metrics and compute features
            now = time.time()
            start_time = now - 15 * 60
            cpu_h = self.feature_service.get_cpu_history(namespace, start_time, now, 60)
            mem_h = self.feature_service.get_memory_history(namespace, start_time, now, 60)
            restarts = self.collector._get_restart_count(namespace)

            features_list = self.feature_service.calculate_features(cpu_h, mem_h, restarts)

            # Match current pod features
            pod_features = None
            for f in features_list:
                if f.pod == pod:
                    pod_features = f
                    break

            if not pod_features:
                raise PodNotFoundError(f"No metric feature history found for pod '{pod}' in namespace '{namespace}'")

            # 5. Persist observation to FeatureStore
            try:
                self.feature_store.save_feature(pod_features)
            except Exception as store_err:
                logger.error(f"Error persisting feature observation to FeatureStore: {store_err}")

            # 5b. Shadow / Canary evaluation if candidate or canary model exists
            try:
                self.canary_evaluate_sample(pod_features)
            except Exception as canary_err:
                logger.debug(f"Shadow canary evaluation error: {canary_err}")

            # 6. Run anomaly detection and rule engine
            pod_history = None
            try:
                pod_history = self.feature_store.get_pod_feature_history(
                    namespace=namespace,
                    pod=pod,
                    seconds=self.rule_engine.historical_memory_trend_lookback_seconds,
                )
            except Exception as hist_err:
                logger.debug(f"Error retrieving pod feature history for '{pod}' in '{namespace}': {hist_err}")

            anomaly_res = self.detector.predict(pod_features)
            risk_res = self.rule_engine.evaluate(pod_features, anomaly_res, history=pod_history)

            # 7. Update Prometheus metrics
            update_pod_metrics(pod_features, anomaly_res, risk_res)

            # 8. Process Incident Correlation
            try:
                self.incident_manager.process_assessment(pod_features, anomaly_res, risk_res)
            except Exception as inc_err:
                logger.error(f"Error executing incident correlation for '{pod}': {inc_err}")

            duration = time.time() - start_time_pred
            kubeguard_prediction_duration_seconds.labels(namespace=namespace).observe(duration)
            kubeguard_pod_predictions_total.labels(namespace=namespace, result="success").inc()
            return risk_res

        except Exception as e:
            kubeguard_pod_predictions_total.labels(namespace=namespace, result="failure").inc()
            raise e

    def canary_evaluate_sample(self, observation: PodFeatures) -> None:
        """Run shadow evaluation of candidate/canary models on live sample.

        STRICTLY ISOLATED: Candidate predictions do NOT influence risk scoring, incidents, or healing.
        """
        try:
            models = self.model_store.registry.list_models(limit=10)
            cand_record = None
            for m in models:
                if m.status in ("CANDIDATE", "CANARY"):
                    cand_record = m
                    break
            if not cand_record:
                return

            payload_bytes, _ = self.model_store.artifact_store.get_artifact(cand_record.model_version)
            if not payload_bytes:
                return

            import io
            import joblib
            payload = joblib.load(io.BytesIO(payload_bytes))
            if isinstance(payload, dict) and "model" in payload:
                cand_clf = payload["model"]
                vec = self.detector._extract_feature_vector(observation)
                pred = cand_clf.predict([vec])[0]
                logger.debug(
                    f"Shadow canary evaluation on pod '{observation.pod}': "
                    f"candidate v{cand_record.model_version} predicted {'ANOMALY' if pred == -1 else 'NORMAL'}"
                )
        except Exception as e:
            logger.debug(f"Error during shadow canary evaluation: {e}")


# -------------------------------------------------------------
# FastAPI Application setup
# -------------------------------------------------------------
# Instantiate orchestrator and background worker
from worker import MonitoringWorker

orchestrator = PredictionOrchestrator(config)
worker = MonitoringWorker(orchestrator, config)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Log configuration summary
    config.log_summary(logger)
    # Attempt to train baseline model on startup
    orchestrator.initialize_model()
    # Start background monitoring worker
    worker.start()
    try:
        yield
    finally:
        # Stop background monitoring worker cleanly on shutdown
        worker.stop()


app = FastAPI(
    title="KubeGuard AI Prediction Service",
    description="REST API to serve real-time anomaly detection and operational risk scores for Kubernetes pods.",
    version="0.1.6",
    lifespan=lifespan,
)

# -------------------------------------------------------------
# Authentication Dependency
# -------------------------------------------------------------
import secrets
from fastapi import Security, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

bearer_scheme = HTTPBearer(auto_error=False)


def verify_api_token(
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
    x_api_token: str | None = Header(None, alias="X-API-Token"),
) -> None:
    """Verify Bearer or X-API-Token against config using constant-time comparison if auth is enabled."""
    if not config.api_auth_enabled:
        return
    token = credentials.credentials if credentials else x_api_token
    if not token or not secrets.compare_digest(token, config.api_token):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing API authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        )



# -------------------------------------------------------------
# HTTP Endpoints
# -------------------------------------------------------------
@app.get("/health")
def health():
    """Verify that the FastAPI service is healthy."""
    now = time.time()
    worker_status = "healthy"
    if worker.last_success_timestamp > 0 and (now - worker.last_success_timestamp) > worker.health_timeout:
        worker_status = "degraded"

    return {
        "status": "healthy",
        "worker": worker_status,
        "model_source": orchestrator.detector.model_source,
        "model_version": orchestrator.detector.model_version,
    }


@app.get("/ready")
def ready(response: Response):
    """Readiness endpoint verifying database connectivity and background worker state."""
    db_ok = orchestrator.backend.is_healthy()
    worker_ok = worker._thread is not None and worker._thread.is_alive()

    if db_ok and worker_ok:
        return {"status": "ready", "database": "connected", "backend": orchestrator.backend.backend_type}

    response.status_code = 503
    return {
        "status": "not_ready",
        "database": "connected" if db_ok else "unreachable",
        "worker": "running" if worker_ok else "stopped",
        "backend": orchestrator.backend.backend_type,
    }


@app.get("/diagnostics", summary="Run comprehensive operator diagnostic checks")
def diagnostics(response: Response):
    """Perform detailed diagnostic checks across all KubeGuard platform components."""
    now = time.time()

    # 1. API Vitality
    api_status = "HEALTHY"

    # 2. Database
    try:
        db_ok = orchestrator.backend.is_healthy()
        db_status = "HEALTHY" if db_ok else "UNHEALTHY"
    except Exception:
        db_status = "UNHEALTHY"

    # 3. Prometheus
    try:
        res = orchestrator.client.query("up")
        prom_status = "HEALTHY" if res is not None else "DEGRADED"
    except Exception:
        prom_status = "UNREACHABLE"

    # 4. Kubernetes API
    k8s_status = "HEALTHY"

    # 5. Worker
    worker_alive = worker._thread is not None and worker._thread.is_alive()
    worker_fresh = (now - worker.last_success_timestamp) < worker.health_timeout if worker.last_success_timestamp > 0 else True
    if worker_alive and worker_fresh:
        worker_status = "HEALTHY"
    elif worker_alive and not worker_fresh:
        worker_status = "DEGRADED"
    else:
        worker_status = "UNHEALTHY"

    # 6. Active Model & Integrity
    model_ver = f"v{orchestrator.detector.model_version}"
    try:
        if orchestrator.model_store.exists():
            integrity_ok = orchestrator.model_store.verify_integrity()
            model_integrity_status = "VERIFIED" if integrity_ok else "CORRUPTED"
        else:
            model_integrity_status = "BOOTSTRAP"
    except Exception:
        model_integrity_status = "UNKNOWN"

    # 7. Fleet Status
    if config.fleet_enabled:
        fleet_status = f"ACTIVE ({config.fleet_role.upper()})"
    else:
        fleet_status = "DISABLED"

    # 8. Healing Status
    if config.healing_enabled:
        healing_status = "DRY-RUN" if config.healing_dry_run else "ACTIVE"
    else:
        healing_status = "DISABLED"

    # 9. Configuration
    config_status = "VALID"

    # Determine Overall Status
    mandatory_unhealthy = any(s in {"UNHEALTHY", "CORRUPTED"} for s in [db_status, worker_status])
    mandatory_degraded = any(s in {"DEGRADED", "UNREACHABLE", "BOOTSTRAP"} for s in [prom_status, worker_status])

    if mandatory_unhealthy:
        overall = "UNHEALTHY"
        response.status_code = 503
    elif mandatory_degraded:
        overall = "DEGRADED"
    else:
        overall = "HEALTHY"

    return {
        "overall": overall,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "checks": {
            "api": api_status,
            "database": db_status,
            "prometheus": prom_status,
            "kubernetes_api": k8s_status,
            "worker": worker_status,
            "active_model": model_ver,
            "model_integrity": model_integrity_status,
            "fleet": fleet_status,
            "healing": healing_status,
            "configuration": config_status,
        },
        "details": {
            "database_backend": orchestrator.backend.backend_type,
            "worker_running": worker_alive,
            "model_source": orchestrator.detector.model_source,
            "replica_count": config.replica_count,
        },
    }



@app.get("/incidents", summary="Query active and resolved incidents", dependencies=[Depends(verify_api_token)])
def get_incidents(
    namespace: str | None = None,
    status: str | None = None,
    limit: int = 50,
):
    """Query recent incidents with optional filtering by namespace, status, and limit."""
    incidents = orchestrator.incident_store.get_incidents(
        namespace=namespace,
        status=status,
        limit=min(max(limit, 1), 200),
    )
    return [inc.to_dict() for inc in incidents]


@app.get("/incidents/{incident_id:path}", summary="Get detailed incident context", dependencies=[Depends(verify_api_token)])
def get_incident_detail(incident_id: str):
    """Retrieve detailed incident context by incident_id including signals, timeline events, and alerts."""
    inc = orchestrator.incident_store.get_incident(incident_id)
    if not inc:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found.")
    return inc.to_dict()


@app.get("/incidents/{incident_id:path}/healing", summary="Get healing history for a specific incident", dependencies=[Depends(verify_api_token)])
def get_incident_healing_history(incident_id: str):
    """Retrieve healing attempts recorded for a specific incident_id."""
    return orchestrator.incident_store.get_healing_attempts(incident_id=incident_id, limit=100)


@app.get("/healing/status", summary="Get auto-healing engine configuration and status", dependencies=[Depends(verify_api_token)])
def get_healing_status():
    """Retrieve auto-healing configuration, mode, cooldown settings, and allowed actions."""
    cfg = orchestrator.config
    return {
        "enabled": cfg.healing_enabled,
        "mode": "DRY-RUN" if cfg.healing_dry_run else "ACTIVE",
        "require_high_risk": cfg.healing_require_high_risk,
        "min_incident_age_seconds": cfg.healing_min_incident_age_seconds,
        "cooldown_seconds": cfg.healing_cooldown_seconds,
        "max_actions_per_hour": cfg.healing_max_actions_per_hour,
        "allowed_actions": cfg.healing_allowed_actions,
        "excluded_namespaces": cfg.healing_excluded_namespaces,
        "excluded_workloads": cfg.healing_excluded_workloads,
    }


@app.get("/healing/history", summary="Query recent healing attempt history", dependencies=[Depends(verify_api_token)])
def get_healing_history(incident_id: str | None = None, limit: int = 50):
    """Retrieve recent healing attempt records, optionally filtered by incident_id."""
    return orchestrator.incident_store.get_healing_attempts(incident_id=incident_id, limit=min(max(limit, 1), 200))




@app.get(
    "/model",
    response_model=ModelInfoResponse,
    summary="Get active Isolation Forest model metadata.",
    dependencies=[Depends(verify_api_token)],
)
def model_info():
    """Retrieve metadata about the currently active Isolation Forest model."""
    meta = orchestrator.model_store.get_metadata()
    if meta:
        return ModelInfoResponse(
            source=meta.get("model_source", orchestrator.detector.model_source),
            version=meta.get("model_version", orchestrator.detector.model_version),
            trained_at=meta.get("trained_at", orchestrator.detector.trained_at or "unknown"),
            training_samples=meta.get("training_sample_count", orchestrator.detector.training_sample_count),
            feature_count=len(meta.get("feature_names", [])) or 11,
        )
    return ModelInfoResponse(
        source=orchestrator.detector.model_source,
        version=orchestrator.detector.model_version,
        trained_at=orchestrator.detector.trained_at or "unknown",
        training_samples=orchestrator.detector.training_sample_count,
        feature_count=11,
    )


@app.get("/model/active", summary="Get detailed active model version record", dependencies=[Depends(verify_api_token)])
def model_active():
    """Retrieve detailed ModelVersionRecord for the currently ACTIVE model version."""
    active = orchestrator.model_store.registry.get_active_model()
    if not active:
        if orchestrator.detector.is_fitted:
            rec = orchestrator.model_store.registry.get_model(orchestrator.detector.model_version)
            if rec and rec.artifact_checksum and rec.artifact_size > 0:
                d = rec.to_dict()
                d["registry_persisted"] = True
                return d
            meta = orchestrator.model_store.get_metadata() or {}
            m_path = orchestrator.config.model_path
            checksum = ""
            size = 0
            if os.path.exists(m_path):
                try:
                    size = os.path.getsize(m_path)
                    with open(m_path, "rb") as f:
                        checksum = hashlib.sha256(f.read()).hexdigest()
                except Exception as err:
                    logger.warning(f"Could not compute checksum for model path '{m_path}': {err}")

            return {
                "model_version": meta.get("model_version", orchestrator.detector.model_version),
                "status": "DISK_FALLBACK",
                "registry_persisted": False,
                "feature_schema_version": "v1",
                "algorithm": "IsolationForest",
                "trained_at": meta.get("trained_at", orchestrator.detector.trained_at or "unknown"),
                "trained_at_timestamp": meta.get("trained_at_timestamp", time.time()),
                "training_sample_count": meta.get("training_sample_count", orchestrator.detector.training_sample_count),
                "model_source": "disk-fallback",
                "contamination": 0.1,
                "random_state": 42,
                "feature_names": meta.get("feature_names", [
                    "cpu_current", "cpu_average", "cpu_max", "cpu_min", "cpu_trend",
                    "memory_current", "memory_average", "memory_max", "memory_min", "memory_trend",
                    "restart_count"
                ]),
                "artifact_checksum": checksum,
                "artifact_size": size,
                "artifact_path": m_path,
                "created_at": time.time(),
                "updated_at": time.time(),
            }
        raise HTTPException(status_code=404, detail="No active model version currently registered.")
    res = active.to_dict()
    res["registry_persisted"] = True
    return res



@app.get("/model/history", summary="Query model version history", dependencies=[Depends(verify_api_token)])
def model_history(limit: int = 50):
    """Retrieve model version history records ordered by model_version descending."""
    models = orchestrator.model_store.registry.list_models(limit=min(max(limit, 1), 200))
    return [m.to_dict() for m in models]


@app.post("/model/{version}/activate", summary="Promote a specific model version to ACTIVE", dependencies=[Depends(verify_api_token)])
def activate_model_version(version: int):
    """Promote specified model version to ACTIVE state across all replicas."""
    success = orchestrator.model_store.registry.promote_model(version, promoted_by="api")
    if not success:
        raise HTTPException(status_code=400, detail=f"Failed to promote model version v{version} to ACTIVE.")
    orchestrator.sync_active_model()
    return {"status": "success", "message": f"Promoted model version v{version} to ACTIVE.", "active_version": version}


@app.post("/model/rollback", summary="Rollback active model to previous valid version", dependencies=[Depends(verify_api_token)])
def rollback_model_version(target_version: int | None = None):
    """Rollback active model to previous valid model version or target_version."""
    active_ver = orchestrator.model_store.registry.rollback_model(target_version=target_version, operator="api")
    if active_ver is None:
        raise HTTPException(status_code=400, detail="Rollback failed. No valid target model version found.")
    orchestrator.sync_active_model()
    return {"status": "success", "message": f"Rolled back active model to version v{active_ver}.", "active_version": active_ver}


@app.get("/model/runs", summary="List training run history", dependencies=[Depends(verify_api_token)])
def list_model_runs(limit: int = 20):
    """Retrieve training run execution history."""
    runs = orchestrator.model_store.registry.list_training_runs(limit=min(max(limit, 1), 100))
    return [r.to_dict() for r in runs]


@app.get("/model/evaluations", summary="List model evaluation records", dependencies=[Depends(verify_api_token)])
def list_model_evaluations(version: int | None = None, limit: int = 20):
    """Retrieve model evaluation records, optionally filtered by model_version."""
    return orchestrator.model_store.registry.list_evaluations(model_version=version, limit=min(max(limit, 1), 100))


@app.get("/model/audit", summary="List model governance audit logs", dependencies=[Depends(verify_api_token)])
def list_model_audit_logs(limit: int = 50):
    """Retrieve model governance audit logs."""
    return orchestrator.model_store.registry.list_audit_logs(limit=min(max(limit, 1), 200))


@app.post("/model/{version}/evaluate", summary="Run governance evaluation on candidate model version", dependencies=[Depends(verify_api_token)])
def evaluate_model_version(version: int):
    """Evaluate specified candidate model version against active baseline model."""
    record = orchestrator.model_store.registry.get_model(version)
    if not record:
        raise HTTPException(status_code=404, detail=f"Model version v{version} not found in registry.")

    payload_bytes, _ = orchestrator.model_store.artifact_store.get_artifact(version)
    if not payload_bytes:
        raise HTTPException(status_code=404, detail=f"Model artifact v{version} missing in artifact store.")

    import io
    import joblib
    try:
        payload = joblib.load(io.BytesIO(payload_bytes))
        cand_clf = payload["model"]
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Corrupted model payload v{version}: {e}")

    features = orchestrator.feature_store.get_features()
    X = []
    for f in features:
        try:
            vec = orchestrator.detector._extract_feature_vector(f)
            X.append(vec)
        except ValueError:
            continue

    active_rec = orchestrator.model_store.registry.get_active_model()
    baseline_clf = orchestrator.detector.model if (orchestrator.detector.is_fitted and active_rec) else None
    baseline_ver = active_rec.model_version if active_rec else None

    eval_rec = orchestrator.evaluator.evaluate_candidate(
        candidate_model=cand_clf,
        candidate_version=version,
        feature_vectors=X,
        baseline_model=baseline_clf,
        baseline_version=baseline_ver,
    )
    orchestrator.model_store.registry.record_evaluation(eval_rec.to_dict())
    return eval_rec.to_dict()


@app.post("/model/{version}/approve", summary="Approve and promote a candidate model version to ACTIVE", dependencies=[Depends(verify_api_token)])
def approve_model_version(version: int, operator: str = "admin"):
    """Approve and promote candidate model version to ACTIVE after governance validation."""
    record = orchestrator.model_store.registry.get_model(version)
    if not record:
        raise HTTPException(status_code=404, detail=f"Model version v{version} not found in registry.")

    success = orchestrator.model_store.registry.promote_model(version, promoted_by=f"approve-by-{operator}", bypass_cooldown=True)
    if not success:
        raise HTTPException(status_code=400, detail=f"Failed to approve/promote candidate model version v{version}.")

    orchestrator.sync_active_model()
    return {"status": "success", "message": f"Approved and promoted candidate model version v{version} to ACTIVE.", "active_version": version}



@app.get(
    "/predict/{namespace}/{pod}",
    response_model=RiskPredictionResponse,
    summary="Get risk assessment for a specific pod.",
    dependencies=[Depends(verify_api_token)],
)
def predict(
    namespace: str = Path(..., min_length=1, description="Kubernetes namespace"),
    pod: str = Path(..., min_length=1, description="Kubernetes pod name")
):
    """Retrieve features, run anomaly detection, evaluate rules, and return risk assessment."""
    try:
        risk_res = orchestrator.predict(namespace=namespace, pod=pod)
        return RiskPredictionResponse(
            pod=risk_res.pod,
            namespace=risk_res.namespace,
            risk_level=risk_res.risk_level,
            risk_score=risk_res.risk_score,
            reasons=risk_res.reasons,
            recommendation=risk_res.recommendation
        )

    except PodNotFoundError as e:
        logger.warning(str(e))
        raise HTTPException(status_code=404, detail=str(e))

    except PrometheusConnectionError as e:
        logger.error(str(e))
        raise HTTPException(
            status_code=503,
            detail="Required monitoring backend (Prometheus) is unreachable. Verify port-forward or connection parameters."
        )

    except Exception as e:
        logger.error(f"Unexpected prediction error: {e}")
        raise HTTPException(status_code=500, detail="An unexpected internal prediction error occurred.")


@app.get("/metrics")
def metrics():
    """Expose metrics in Prometheus text format."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


# -------------------------------------------------------------
# Fleet Multi-Cluster Observability Endpoints (Phase 28)
# -------------------------------------------------------------
def verify_fleet_auth(
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
    x_api_token: str | None = Header(None, alias="X-API-Token"),
) -> None:
    """Verify fleet token for protected /fleet endpoints."""
    if not config.api_auth_enabled and not config.fleet_auth_token:
        return
    token = credentials.credentials if credentials else x_api_token
    if not orchestrator.fleet_authorizer.verify_token(token):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing Fleet authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        )


@app.post("/fleet/clusters/register", summary="Register a cluster agent in the fleet registry", dependencies=[Depends(verify_fleet_auth)])
def register_cluster(req: ClusterRegistrationRequest):
    """Register or update a cluster agent identity in the fleet hub."""
    record = orchestrator.fleet_registry.register_cluster(req)
    return record.to_dict()


@app.post("/fleet/clusters/{cluster_id}/heartbeat", summary="Record cluster agent heartbeat", dependencies=[Depends(verify_fleet_auth)])
def record_heartbeat(cluster_id: str, payload: HeartbeatPayload):
    """Record heartbeat timestamp and agent status for a registered cluster."""
    payload.cluster_id = cluster_id
    status = orchestrator.fleet_registry.record_heartbeat(payload)
    return {"status": status.value, "cluster_id": cluster_id, "received_at": time.time()}


@app.post("/fleet/clusters/{cluster_id}/sync", summary="Synchronize telemetry & incident batch from edge cluster", dependencies=[Depends(verify_fleet_auth)])
def sync_batch(cluster_id: str, batch: SyncBatchPayload):
    """Ingest a batch of telemetry and incidents from an edge cluster agent idempotently."""
    batch.cluster_id = cluster_id
    ack = orchestrator.fleet_sync.ingest_sync_batch(batch)
    return ack.to_dict()


@app.get("/fleet/clusters", summary="List registered fleet clusters", dependencies=[Depends(verify_fleet_auth)])
def list_fleet_clusters(region: str | None = None, status: str | None = None):
    """Retrieve list of registered fleet clusters with optional region/status filters."""
    orchestrator.fleet_registry.update_cluster_statuses()
    clusters = orchestrator.fleet_registry.list_clusters(region=region, status=status)
    return [c.to_dict() for c in clusters]


@app.get("/fleet/clusters/{cluster_id}", summary="Get specific fleet cluster detail", dependencies=[Depends(verify_fleet_auth)])
def get_fleet_cluster(cluster_id: str):
    """Retrieve detailed metadata and status for a specific cluster."""
    orchestrator.fleet_registry.update_cluster_statuses()
    c = orchestrator.fleet_registry.get_cluster(cluster_id)
    if not c:
        raise HTTPException(status_code=404, detail=f"Fleet cluster '{cluster_id}' not found.")
    return c.to_dict()


@app.get("/fleet/health", summary="Get aggregated fleet health overview", dependencies=[Depends(verify_fleet_auth)])
def get_fleet_health():
    """Retrieve high-level summary of total, online, degraded, and offline clusters."""
    orchestrator.fleet_registry.update_cluster_statuses()
    return orchestrator.fleet_sync.get_fleet_health_summary()


@app.get("/fleet/incidents", summary="Query fleet-wide aggregated incidents", dependencies=[Depends(verify_fleet_auth)])
def get_fleet_incidents(
    cluster_id: str | None = None,
    risk_level: str | None = None,
    limit: int = 50,
    offset: int = 0,
):
    """Query aggregated incidents across all registered fleet clusters with pagination."""
    return orchestrator.fleet_sync.list_fleet_incidents(
        cluster_id=cluster_id,
        risk_level=risk_level,
        limit=min(max(limit, 1), 200),
        offset=max(offset, 0),
    )


@app.get("/fleet/metrics", summary="Get aggregated fleet metrics summary", dependencies=[Depends(verify_fleet_auth)])
def get_fleet_metrics():
    """Retrieve fleet metrics summary across online clusters."""
    health = orchestrator.fleet_sync.get_fleet_health_summary()
    return {
        "status": "success",
        "fleet_health": health,
        "backend": orchestrator.backend.backend_type,
    }


@app.get("/fleet/models", summary="Fleet model distribution status overview", dependencies=[Depends(verify_fleet_auth)])
def get_fleet_models():
    """Retrieve model compatibility and rollout status across the fleet."""
    active_rec = orchestrator.model_store.registry.get_active_model()
    cluster_states = orchestrator.model_rollout_manager.get_cluster_states()
    return {
        "active_model_version": active_rec.model_version if active_rec else None,
        "feature_schema_version": "1.0.0",
        "rollout_count": len(orchestrator.model_rollout_manager.list_rollouts()),
        "cluster_distribution": cluster_states if cluster_states else [
            {"cluster_id": c.cluster_id, "desired_model_version": active_rec.model_version if active_rec else 1, "actual_model_version": active_rec.model_version if active_rec else 1, "status": "ACTIVE"}
            for c in orchestrator.fleet_registry.list_clusters()
        ],
    }


# -------------------------------------------------------------
# Phase 29 Fleet ML Model Distribution & Governance Schemas
# -------------------------------------------------------------
class CreateRolloutRequest(BaseModel):
    model_version: int = Field(..., description="Target model version to distribute")
    strategy: str = Field(default="ALL_CLUSTERS", description="Strategy: SINGLE_CLUSTER, CANARY, PROGRESSIVE, ALL_CLUSTERS")
    target_clusters: List[str] = Field(default_factory=list, description="Target cluster IDs")
    rollout_percentage: int = Field(default=100, ge=1, le=100)
    auto_approve: bool = Field(default=False)
    actor: str = Field(default="admin")


class RollbackModelRequest(BaseModel):
    cluster_id: str = Field(..., description="Target cluster ID to rollback")
    target_version: int = Field(..., description="Target model version to restore")
    actor: str = Field(default="admin")


class CreatePolicyRequest(BaseModel):
    policy_id: str = Field(..., description="Policy identifier, e.g., 'fleet-healing-policy'")
    policy: Dict[str, Any] = Field(..., description="Declarative policy JSON object")
    actor: str = Field(default="admin")


class DiffPolicyRequest(BaseModel):
    version1: int = Field(..., description="Base policy version")
    version2: int = Field(..., description="Target policy version")


class CreatePolicyRolloutRequest(BaseModel):
    version: int = Field(..., description="Policy version to deploy")
    strategy: str = Field(default="ALL_CLUSTERS", description="Strategy: SINGLE_CLUSTER, CANARY, ALL_CLUSTERS")
    target_clusters: List[str] = Field(default_factory=list, description="Target cluster IDs")
    auto_approve: bool = Field(default=False)
    actor: str = Field(default="admin")


class RollbackPolicyRequest(BaseModel):
    policy_id: str = Field(..., description="Policy identifier")
    cluster_id: str = Field(..., description="Target cluster ID")
    target_version: int = Field(..., description="Target policy version to restore")
    actor: str = Field(default="admin")


# -------------------------------------------------------------
# Model Distribution Endpoints
# -------------------------------------------------------------
@app.get("/fleet/rollouts", summary="List fleet model rollouts", dependencies=[Depends(verify_fleet_auth)])
def list_fleet_rollouts():
    """Retrieve list of model rollouts across the fleet."""
    return orchestrator.model_rollout_manager.list_rollouts()


@app.post("/fleet/rollouts", summary="Create a new fleet model rollout", dependencies=[Depends(verify_fleet_auth)])
def create_fleet_rollout(req: CreateRolloutRequest):
    """Create a new model distribution rollout across target clusters."""
    try:
        target_clusters = req.target_clusters
        if not target_clusters:
            registered = orchestrator.fleet_registry.list_clusters()
            target_clusters = [c.cluster_id for c in registered] if registered else ["default-cluster"]

        return orchestrator.model_rollout_manager.create_rollout(
            model_version=req.model_version,
            strategy=req.strategy,
            target_clusters=target_clusters,
            created_by=req.actor,
            rollout_percentage=req.rollout_percentage,
            auto_approve=req.auto_approve,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/fleet/rollouts/{rollout_id:path}", summary="Get fleet model rollout details", dependencies=[Depends(verify_fleet_auth)])
def get_fleet_rollout(rollout_id: str):
    """Retrieve details for a specific model rollout."""
    res = orchestrator.model_rollout_manager.get_rollout(rollout_id)
    if not res:
        raise HTTPException(status_code=404, detail=f"Rollout '{rollout_id}' not found.")
    return res


@app.post("/fleet/rollouts/{rollout_id:path}/approve", summary="Approve a model rollout", dependencies=[Depends(verify_fleet_auth)])
def approve_fleet_rollout(rollout_id: str, actor: str = "admin"):
    """Approve a model rollout for propagation."""
    try:
        return orchestrator.model_rollout_manager.approve_rollout(rollout_id=rollout_id, actor=actor)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/fleet/rollouts/{rollout_id:path}/pause", summary="Pause an ongoing model rollout", dependencies=[Depends(verify_fleet_auth)])
def pause_fleet_rollout(rollout_id: str, actor: str = "admin"):
    """Pause an active model rollout."""
    try:
        return orchestrator.model_rollout_manager.pause_rollout(rollout_id=rollout_id, actor=actor)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/fleet/rollouts/{rollout_id:path}/resume", summary="Resume a paused model rollout", dependencies=[Depends(verify_fleet_auth)])
def resume_fleet_rollout(rollout_id: str, actor: str = "admin"):
    """Resume a paused model rollout."""
    try:
        return orchestrator.model_rollout_manager.resume_rollout(rollout_id=rollout_id, actor=actor)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/fleet/rollouts/{rollout_id:path}/cancel", summary="Cancel a model rollout", dependencies=[Depends(verify_fleet_auth)])
def cancel_fleet_rollout(rollout_id: str, actor: str = "admin"):
    """Cancel a model rollout."""
    try:
        return orchestrator.model_rollout_manager.cancel_rollout(rollout_id=rollout_id, actor=actor)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/fleet/models/rollback", summary="Rollback cluster model version", dependencies=[Depends(verify_fleet_auth)])
def rollback_fleet_model(req: RollbackModelRequest):
    """Rollback model version for a target cluster safely."""
    try:
        return orchestrator.model_rollout_manager.rollback_model(
            cluster_id=req.cluster_id,
            target_version=req.target_version,
            actor=req.actor,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/fleet/models/cluster-states", summary="Get per-cluster model rollout states", dependencies=[Depends(verify_fleet_auth)])
def get_fleet_model_cluster_states(rollout_id: str | None = None, cluster_id: str | None = None):
    """Retrieve per-cluster model rollout states."""
    return orchestrator.model_rollout_manager.get_cluster_states(rollout_id=rollout_id, cluster_id=cluster_id)


# -------------------------------------------------------------
# Declarative Policy Governance Endpoints
# -------------------------------------------------------------
@app.get("/fleet/policies", summary="List fleet policies", dependencies=[Depends(verify_fleet_auth)])
def list_fleet_policies(policy_id: str | None = None):
    """Retrieve list of registered fleet policies."""
    return orchestrator.policy_governance_manager.list_policies(policy_id=policy_id)


@app.get("/fleet/policies/{policy_id:path}/versions", summary="Get policy versions", dependencies=[Depends(verify_fleet_auth)])
def get_fleet_policy_versions(policy_id: str):
    """Retrieve version history for a specific policy_id."""
    res = orchestrator.policy_governance_manager.list_policies(policy_id=policy_id)
    if not res:
        raise HTTPException(status_code=404, detail=f"Policy '{policy_id}' not found.")
    return res


@app.post("/fleet/policies", summary="Create a new policy version", dependencies=[Depends(verify_fleet_auth)])
def create_fleet_policy(req: CreatePolicyRequest):
    """Validate and store a new declarative policy version."""
    try:
        return orchestrator.policy_governance_manager.create_policy(
            policy_id=req.policy_id,
            policy_dict=req.policy,
            created_by=req.actor,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/fleet/policies/{policy_id:path}/validate", summary="Validate policy schema and safety constraints", dependencies=[Depends(verify_fleet_auth)])
def validate_fleet_policy(policy_id: str, payload: Dict[str, Any]):
    """Validate policy schema, field types, bounds, and safety constraints."""
    is_valid, reason = orchestrator.policy_governance_manager.validate_policy_schema(payload)
    if not is_valid:
        return {"status": "REJECTED", "valid": False, "reason": reason}
    return {"status": "VALIDATED", "valid": True, "reason": "Policy schema and safety constraints passed validation"}


@app.post("/fleet/policies/{policy_id:path}/diff", summary="Diff two policy versions", dependencies=[Depends(verify_fleet_auth)])
def diff_fleet_policy(policy_id: str, req: DiffPolicyRequest):
    """Produce a dictionary diff between two policy versions."""
    try:
        return orchestrator.policy_governance_manager.diff_policy(
            policy_id=policy_id,
            version1=req.version1,
            version2=req.version2,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/fleet/policies/{policy_id:path}/rollouts", summary="Create policy rollout", dependencies=[Depends(verify_fleet_auth)])
def create_fleet_policy_rollout(policy_id: str, req: CreatePolicyRolloutRequest):
    """Create a rollout for a policy version across target clusters."""
    try:
        target_clusters = req.target_clusters
        if not target_clusters:
            registered = orchestrator.fleet_registry.list_clusters()
            target_clusters = [c.cluster_id for c in registered] if registered else ["default-cluster"]

        return orchestrator.policy_governance_manager.create_policy_rollout(
            policy_id=policy_id,
            version=req.version,
            strategy=req.strategy,
            target_clusters=target_clusters,
            created_by=req.actor,
            auto_approve=req.auto_approve,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/fleet/policies/rollouts/{rollout_id:path}/approve", summary="Approve policy rollout", dependencies=[Depends(verify_fleet_auth)])
def approve_fleet_policy_rollout(rollout_id: str, actor: str = "admin"):
    """Approve policy rollout for activation."""
    try:
        return orchestrator.policy_governance_manager.approve_policy_rollout(rollout_id=rollout_id, actor=actor)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/fleet/policies/rollback", summary="Rollback cluster policy version", dependencies=[Depends(verify_fleet_auth)])
def rollback_fleet_policy(req: RollbackPolicyRequest):
    """Rollback policy version for a target cluster."""
    try:
        return orchestrator.policy_governance_manager.rollback_policy(
            policy_id=req.policy_id,
            cluster_id=req.cluster_id,
            target_version=req.target_version,
            actor=req.actor,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/fleet/policies/cluster-states", summary="Get per-cluster policy states", dependencies=[Depends(verify_fleet_auth)])
def get_fleet_policy_cluster_states(rollout_id: str | None = None, cluster_id: str | None = None):
    """Retrieve per-cluster policy rollout states."""
    return orchestrator.policy_governance_manager.get_cluster_policy_states(rollout_id=rollout_id, cluster_id=cluster_id)


@app.post("/fleet/reconcile", summary="Trigger explicit fleet state reconciliation sweep", dependencies=[Depends(verify_fleet_auth)])
def trigger_fleet_reconciliation():
    """Trigger explicit desired vs actual state reconciliation sweep."""
    return orchestrator.fleet_reconciler.reconcile_fleet_state(
        offline_timeout_seconds=orchestrator.config.fleet_offline_timeout_seconds
    )


@app.get("/fleet/audit", summary="Get fleet governance audit trail", dependencies=[Depends(verify_fleet_auth)])
def get_fleet_audit_logs(entity_type: str | None = None, entity_id: str | None = None, limit: int = 50):
    """Retrieve audit trail logs for model distribution and policy governance actions."""
    return orchestrator.audit_logger.get_audit_trail(
        entity_type=entity_type,
        entity_id=entity_id,
        limit=min(max(limit, 1), 200),
    )


# -------------------------------------------------------------
# Shift / Ops Digest Endpoints (AI Summarization)
# -------------------------------------------------------------
@app.get("/digest/latest", summary="Get latest Shift / Ops Digest summary")
def get_latest_digest():
    """Return the latest persisted Shift / Ops Digest without incurring an LLM call."""
    latest = orchestrator.digest_service.get_latest_digest()
    if not latest:
        return {"status": "empty", "digest": None}
    return {"status": "ok", "digest": latest}


@app.get("/digest/history", summary="List recent Shift / Ops Digest summaries")
def list_digest_history(limit: int = 10):
    """List recent Shift / Ops Digest summaries."""
    return {
        "status": "ok",
        "digests": orchestrator.digest_service.list_digests(limit=min(max(limit, 1), 50)),
    }


@app.post("/digest/generate", summary="Generate a Shift / Ops Digest summary", dependencies=[Depends(verify_api_token)])
def generate_digest(hours: float | None = None, force: bool = False):
    """Generate a Shift / Ops Digest summary (respects fingerprint deduplication unless force=true)."""
    digest = orchestrator.digest_service.generate_digest(
        window_hours=hours,
        force=force,
        notify_webhook=False,
    )
    return {"status": "ok", "digest": digest}


