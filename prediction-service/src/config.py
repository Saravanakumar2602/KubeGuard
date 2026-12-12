"""Centralized configuration object for KubeGuard AI prediction service."""

from __future__ import annotations

import os
import logging
from dataclasses import dataclass, field
from typing import List

logger = logging.getLogger("kubeguard-config")

VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
VALID_LOG_FORMATS = {"text", "json"}


@dataclass
class KubeGuardConfig:
    """Validated configuration for KubeGuard service environment variables."""

    prometheus_url: str = field(
        default_factory=lambda: os.environ.get("PROMETHEUS_URL", "http://localhost:9090")
    )
    monitor_namespaces: List[str] = field(default_factory=list)
    monitor_interval_seconds: float = 30.0
    feature_store_path: str = field(
        default_factory=lambda: os.environ.get("FEATURE_STORE_PATH", "/data/kubeguard.db")
    )
    feature_retention_days: int = 7
    historical_memory_trend_lookback_seconds: float = 3600.0
    historical_memory_trend_weight: int = 15
    model_path: str = field(
        default_factory=lambda: os.environ.get("MODEL_PATH", "/data/kubeguard-isolation-forest.joblib")
    )
    min_training_samples: int = 50
    model_retrain_interval_seconds: float = 3600.0
    log_level: str = "INFO"
    log_format: str = "text"
    worker_health_timeout_seconds: float = 90.0
    alertmanager_url: str = field(
        default_factory=lambda: os.environ.get(
            "ALERTMANAGER_URL", "http://kube-prometheus-stack-alertmanager.monitoring.svc:9093"
        )
    )
    incident_resolution_grace_seconds: float = 120.0
    incident_retention_days: int = 30
    api_auth_enabled: bool = False
    api_token: str = ""
    healing_enabled: bool = False
    healing_dry_run: bool = True
    healing_require_high_risk: bool = True
    healing_min_incident_age_seconds: float = 60.0
    healing_cooldown_seconds: float = 300.0
    healing_max_actions_per_hour: int = 3
    healing_allowed_actions: List[str] = field(default_factory=lambda: ["restart"])
    healing_excluded_namespaces: List[str] = field(
        default_factory=lambda: ["kube-system", "monitoring", "kubeguard"]
    )
    healing_excluded_workloads: List[str] = field(default_factory=list)
    healing_pod_evict_respect_pdb: bool = True
    webhook_enabled: bool = False
    webhook_url: str = ""
    webhook_method: str = "POST"
    webhook_headers: str = ""
    webhook_timeout_seconds: float = 10.0
    webhook_secret: str = ""
    database_backend: str = "sqlite"
    database_host: str = "localhost"
    database_port: int = 5432
    database_name: str = "kubeguard"
    database_user: str = "postgres"
    database_password: str = ""
    database_sslmode: str = "disable"
    database_pool_size: int = 5
    database_max_overflow: int = 10
    replica_count: int = 1
    ml_retraining_enabled: bool = False
    ml_auto_promotion: bool = False
    ml_require_evaluation: bool = True
    ml_require_canary: bool = True
    ml_canary_duration_seconds: float = 300.0
    ml_promotion_cooldown_seconds: float = 60.0
    ml_keep_versions: int = 5
    fleet_enabled: bool = False
    fleet_role: str = "agent"
    fleet_hub_url: str = ""
    fleet_cluster_id: str = field(default_factory=lambda: os.environ.get("FLEET_CLUSTER_ID", ""))
    fleet_cluster_name: str = field(default_factory=lambda: os.environ.get("FLEET_CLUSTER_NAME", "default-cluster"))
    fleet_region: str = field(default_factory=lambda: os.environ.get("FLEET_REGION", "ap-south-1"))
    fleet_environment: str = field(default_factory=lambda: os.environ.get("FLEET_ENVIRONMENT", "production"))
    fleet_heartbeat_interval_seconds: float = 15.0
    fleet_offline_timeout_seconds: float = 60.0
    fleet_sync_interval_seconds: float = 15.0
    fleet_batch_size: int = 100
    fleet_max_buffer_events: int = 10000
    fleet_retry_initial_delay_seconds: float = 1.0
    fleet_retry_max_delay_seconds: float = 60.0
    fleet_auth_token: str = ""
    fleet_model_distribution_enabled: bool = False
    fleet_policy_governance_enabled: bool = False
    fleet_rollout_auto_promotion: bool = False
    digest_enabled: bool = False
    llm_provider: str = "auto"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/models"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-3-5-haiku-latest"
    anthropic_base_url: str = "https://api.anthropic.com/v1"
    digest_interval_hours: float = 6.0
    digest_max_output_tokens: int = 900
    digest_cache_ttl_seconds: float = 300.0
    digest_skip_unchanged: bool = True
    digest_webhook_url: str = ""
    digest_event_cooldown_seconds: float = 3600.0
    digest_guardrails_enabled: bool = True
    digest_max_payload_bytes: int = 32000
    digest_max_daily_calls: int = 48
    digest_max_daily_tokens: int = 100000
    digest_circuit_breaker_threshold: int = 3
    digest_circuit_breaker_cooldown_seconds: float = 300.0


    @classmethod
    def from_env(cls) -> KubeGuardConfig:
        """Construct and validate KubeGuardConfig from process environment variables."""
        # 1. Namespaces
        raw_ns = os.environ.get("MONITOR_NAMESPACES", "demo,kubeguard-test")
        namespaces = [ns.strip() for ns in raw_ns.split(",") if ns.strip()]
        if not namespaces:
            namespaces = ["demo"]

        # 2. Monitor interval
        raw_interval = os.environ.get("MONITOR_INTERVAL_SECONDS", "30")
        try:
            monitor_interval = float(raw_interval)
            if monitor_interval <= 0:
                raise ValueError
        except ValueError:
            raise ValueError(f"Invalid MONITOR_INTERVAL_SECONDS value '{raw_interval}'. Must be a positive number.")

        # 3. Retention days
        raw_retention = os.environ.get("FEATURE_RETENTION_DAYS", "7")
        try:
            retention_days = int(raw_retention)
            if retention_days < 1:
                raise ValueError
        except ValueError:
            raise ValueError(f"Invalid FEATURE_RETENTION_DAYS value '{raw_retention}'. Must be an integer >= 1.")

        # 4. Min training samples
        raw_min_samples = os.environ.get("MIN_TRAINING_SAMPLES", "50")
        try:
            min_samples = int(raw_min_samples)
            if min_samples < 1:
                raise ValueError
        except ValueError:
            raise ValueError(f"Invalid MIN_TRAINING_SAMPLES value '{raw_min_samples}'. Must be an integer >= 1.")

        # 5. Model retrain interval
        raw_retrain_int = os.environ.get("MODEL_RETRAIN_INTERVAL_SECONDS", "3600")
        try:
            retrain_interval = float(raw_retrain_int)
            if retrain_interval <= 0:
                raise ValueError
        except ValueError:
            raise ValueError(
                f"Invalid MODEL_RETRAIN_INTERVAL_SECONDS value '{raw_retrain_int}'. Must be a positive number."
            )

        # 6. Log level
        log_level = os.environ.get("LOG_LEVEL", "INFO").upper()
        if log_level not in VALID_LOG_LEVELS:
            raise ValueError(
                f"Invalid LOG_LEVEL '{log_level}'. Must be one of {sorted(list(VALID_LOG_LEVELS))}."
            )

        # 7. Log format
        log_format = os.environ.get("LOG_FORMAT", "text").lower()
        if log_format not in VALID_LOG_FORMATS:
            raise ValueError(
                f"Invalid LOG_FORMAT '{log_format}'. Must be one of {sorted(list(VALID_LOG_FORMATS))}."
            )

        # 8. Worker health timeout
        raw_timeout = os.environ.get("WORKER_HEALTH_TIMEOUT_SECONDS", "90")
        try:
            health_timeout = float(raw_timeout)
            if health_timeout <= 0:
                raise ValueError
        except ValueError:
            raise ValueError(
                f"Invalid WORKER_HEALTH_TIMEOUT_SECONDS value '{raw_timeout}'. Must be a positive number."
            )

        # 9. Incident resolution grace seconds
        raw_grace = os.environ.get("INCIDENT_RESOLUTION_GRACE_SECONDS", "120")
        try:
            grace_seconds = float(raw_grace)
            if grace_seconds < 0:
                raise ValueError
        except ValueError:
            raise ValueError(
                f"Invalid INCIDENT_RESOLUTION_GRACE_SECONDS value '{raw_grace}'. Must be a non-negative number."
            )

        # 10. Incident retention days
        raw_inc_retention = os.environ.get("INCIDENT_RETENTION_DAYS", "30")
        try:
            inc_retention = int(raw_inc_retention)
            if inc_retention < 1:
                raise ValueError
        except ValueError:
            raise ValueError(
                f"Invalid INCIDENT_RETENTION_DAYS value '{raw_inc_retention}'. Must be an integer >= 1."
            )

        # 11. API Auth
        raw_auth = os.environ.get("API_AUTH_ENABLED", "false").strip().lower()
        api_auth_enabled = raw_auth in {"true", "1", "yes"}
        api_token = os.environ.get("API_TOKEN", "").strip()

        # 12. Healing config
        raw_h_enabled = os.environ.get("HEALING_ENABLED", "false").strip().lower()
        healing_enabled = raw_h_enabled in {"true", "1", "yes"}

        raw_h_dry_run = os.environ.get("HEALING_DRY_RUN", "true").strip().lower()
        healing_dry_run = raw_h_dry_run not in {"false", "0", "no"}

        raw_h_req_high = os.environ.get("HEALING_REQUIRE_HIGH_RISK", "true").strip().lower()
        healing_require_high_risk = raw_h_req_high not in {"false", "0", "no"}

        healing_min_age = float(os.environ.get("HEALING_MIN_INCIDENT_AGE_SECONDS", "60"))
        healing_cooldown = float(os.environ.get("HEALING_COOLDOWN_SECONDS", "300"))
        healing_max_hourly = int(os.environ.get("HEALING_MAX_ACTIONS_PER_HOUR", "3"))

        raw_h_actions = os.environ.get("HEALING_ALLOWED_ACTIONS", "restart")
        healing_allowed_actions = [a.strip().lower() for a in raw_h_actions.split(",") if a.strip()]

        raw_h_exc_ns = os.environ.get("HEALING_EXCLUDED_NAMESPACES", "kube-system,monitoring,kubeguard")
        healing_excluded_namespaces = [ns.strip() for ns in raw_h_exc_ns.split(",") if ns.strip()]

        raw_h_exc_wl = os.environ.get("HEALING_EXCLUDED_WORKLOADS", "")
        healing_excluded_workloads = [wl.strip() for wl in raw_h_exc_wl.split(",") if wl.strip()]

        # 13. Database & HA config
        database_backend = os.environ.get("DATABASE_BACKEND", "sqlite").strip().lower()
        if database_backend not in {"sqlite", "postgresql"}:
            raise ValueError(f"Invalid DATABASE_BACKEND '{database_backend}'. Must be 'sqlite' or 'postgresql'.")

        database_host = os.environ.get("DATABASE_HOST", "localhost").strip()
        database_port = int(os.environ.get("DATABASE_PORT", "5432"))
        database_name = os.environ.get("DATABASE_NAME", "kubeguard").strip()
        database_user = os.environ.get("DATABASE_USER", "postgres").strip()
        database_password = os.environ.get("DATABASE_PASSWORD", "")
        database_sslmode = os.environ.get("DATABASE_SSLMODE", "disable").strip()
        database_pool_size = int(os.environ.get("DATABASE_POOL_SIZE", "5"))
        database_max_overflow = int(os.environ.get("DATABASE_MAX_OVERFLOW", "10"))
        replica_count = int(os.environ.get("REPLICA_COUNT", "1"))

        # Startup Validation Rules
        if database_backend == "sqlite" and replica_count > 1:
            raise ValueError("PostgreSQL is required for multi-replica KubeGuard deployments (database.backend=sqlite with replicaCount > 1 is invalid).")

        if database_backend == "postgresql" and not database_host:
            raise ValueError("DATABASE_HOST must be provided when DATABASE_BACKEND=postgresql.")

        if api_auth_enabled and not api_token:
            raise ValueError("API_TOKEN must be provided when API_AUTH_ENABLED=true.")

        if healing_min_age < 0:
            raise ValueError("HEALING_MIN_INCIDENT_AGE_SECONDS cannot be negative.")

        if healing_cooldown < 0:
            raise ValueError("HEALING_COOLDOWN_SECONDS cannot be negative.")

        if healing_max_hourly < 1:
            raise ValueError("HEALING_MAX_ACTIONS_PER_HOUR must be an integer >= 1.")

        # 14. Webhook config
        raw_wh_enabled = os.environ.get("WEBHOOK_ENABLED", "false").strip().lower()
        webhook_enabled = raw_wh_enabled in {"true", "1", "yes"}
        webhook_url = os.environ.get("WEBHOOK_URL", "").strip()
        webhook_method = os.environ.get("WEBHOOK_METHOD", "POST").upper()
        webhook_headers = os.environ.get("WEBHOOK_HEADERS", "").strip()
        webhook_timeout = float(os.environ.get("WEBHOOK_TIMEOUT_SECONDS", "10.0"))
        webhook_secret = os.environ.get("WEBHOOK_SECRET", "").strip()

        if webhook_enabled and not webhook_url:
            raise ValueError("WEBHOOK_URL must be provided when WEBHOOK_ENABLED=true.")
        if webhook_enabled and not (webhook_url.startswith("http://") or webhook_url.startswith("https://")):
            raise ValueError("WEBHOOK_URL must start with http:// or https://.")

        # 15. ML Governance & Retraining config
        raw_ml_retrain = os.environ.get("ML_RETRAINING_ENABLED", "false").strip().lower()
        ml_retraining_enabled = raw_ml_retrain in {"true", "1", "yes"}

        raw_ml_autopromote = os.environ.get("ML_AUTO_PROMOTION", "false").strip().lower()
        ml_auto_promotion = raw_ml_autopromote in {"true", "1", "yes"}

        raw_ml_req_eval = os.environ.get("ML_REQUIRE_EVALUATION", "true").strip().lower()
        ml_require_evaluation = raw_ml_req_eval not in {"false", "0", "no"}

        raw_ml_req_canary = os.environ.get("ML_REQUIRE_CANARY", "true").strip().lower()
        ml_require_canary = raw_ml_req_canary not in {"false", "0", "no"}

        ml_canary_duration = float(os.environ.get("ML_CANARY_DURATION_SECONDS", "300"))
        ml_promotion_cooldown = float(os.environ.get("ML_PROMOTION_COOLDOWN_SECONDS", "60"))
        ml_keep_versions = int(os.environ.get("ML_KEEP_VERSIONS", "5"))

        # 16. Fleet Multi-Cluster config
        raw_fleet_enabled = os.environ.get("FLEET_ENABLED", "false").strip().lower()
        fleet_enabled = raw_fleet_enabled in {"true", "1", "yes"}
        fleet_role = os.environ.get("FLEET_ROLE", "agent").strip().lower()
        fleet_hub_url = os.environ.get("FLEET_HUB_URL", "").strip()
        fleet_cluster_id = os.environ.get("FLEET_CLUSTER_ID", "").strip()
        fleet_cluster_name = os.environ.get("FLEET_CLUSTER_NAME", "default-cluster").strip()
        fleet_region = os.environ.get("FLEET_REGION", "ap-south-1").strip()
        fleet_environment = os.environ.get("FLEET_ENVIRONMENT", "production").strip()
        fleet_heartbeat_interval = float(os.environ.get("FLEET_HEARTBEAT_INTERVAL_SECONDS", "15.0"))
        fleet_offline_timeout = float(os.environ.get("FLEET_OFFLINE_TIMEOUT_SECONDS", "60.0"))
        fleet_sync_interval = float(os.environ.get("FLEET_SYNC_INTERVAL_SECONDS", "15.0"))
        fleet_batch_size = int(os.environ.get("FLEET_BATCH_SIZE", "100"))
        fleet_max_buffer = int(os.environ.get("FLEET_MAX_BUFFER_EVENTS", "10000"))
        fleet_retry_initial = float(os.environ.get("FLEET_RETRY_INITIAL_DELAY_SECONDS", "1.0"))
        fleet_retry_max = float(os.environ.get("FLEET_RETRY_MAX_DELAY_SECONDS", "60.0"))
        fleet_auth_token = os.environ.get("FLEET_AUTH_TOKEN", "").strip()

        if fleet_enabled:
            if fleet_role not in {"agent", "hub"}:
                raise ValueError(f"Invalid FLEET_ROLE '{fleet_role}'. Must be 'agent' or 'hub'.")
            if fleet_role == "agent" and not fleet_hub_url:
                raise ValueError("FLEET_HUB_URL must be provided when FLEET_ENABLED=true and FLEET_ROLE=agent.")
            if fleet_heartbeat_interval <= 0:
                raise ValueError("FLEET_HEARTBEAT_INTERVAL_SECONDS must be a positive number.")

        raw_fleet_md = os.environ.get("FLEET_MODEL_DISTRIBUTION_ENABLED", "false").strip().lower()
        fleet_model_distribution_enabled = raw_fleet_md in {"true", "1", "yes"}

        raw_fleet_pg = os.environ.get("FLEET_POLICY_GOVERNANCE_ENABLED", "false").strip().lower()
        fleet_policy_governance_enabled = raw_fleet_pg in {"true", "1", "yes"}

        raw_fleet_ap = os.environ.get("FLEET_ROLLOUT_AUTO_PROMOTION", "false").strip().lower()
        fleet_rollout_auto_promotion = raw_fleet_ap in {"true", "1", "yes"}

        raw_hist_lookback = os.environ.get("HISTORICAL_MEMORY_TREND_LOOKBACK_SECONDS", "3600")
        try:
            hist_lookback = float(raw_hist_lookback)
            if hist_lookback <= 0:
                raise ValueError
        except ValueError:
            hist_lookback = 3600.0

        raw_hist_weight = os.environ.get("HISTORICAL_MEMORY_TREND_WEIGHT", "15")
        try:
            hist_weight = int(raw_hist_weight)
            if hist_weight < 0:
                raise ValueError
        except ValueError:
            hist_weight = 15

        # Shift / Ops Digest & Multi-Provider Enterprise AI settings
        raw_digest_enabled = os.environ.get("DIGEST_ENABLED", "false").strip().lower()
        digest_enabled = raw_digest_enabled in {"true", "1", "yes"}
        llm_provider = os.environ.get("LLM_PROVIDER", "auto").strip().lower() or "auto"
        if llm_provider not in {"auto", "gemini", "openai", "anthropic", "none"}:
            raise ValueError(
                f"Invalid LLM_PROVIDER '{llm_provider}'. Must be one of: auto, gemini, openai, anthropic, none."
            )

        gemini_api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        gemini_model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
        gemini_base_url = (
            os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/models").strip()
            or "https://generativelanguage.googleapis.com/v1beta/models"
        )

        openai_api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        openai_model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
        openai_base_url = (
            os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").strip()
            or "https://api.openai.com/v1"
        )

        anthropic_api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        anthropic_model = os.environ.get("ANTHROPIC_MODEL", "claude-3-5-haiku-latest").strip() or "claude-3-5-haiku-latest"
        anthropic_base_url = (
            os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com/v1").strip()
            or "https://api.anthropic.com/v1"
        )

        raw_digest_guardrails = os.environ.get("DIGEST_GUARDRAILS_ENABLED", "true").strip().lower()
        digest_guardrails_enabled = raw_digest_guardrails not in {"false", "0", "no"}

        try:
            digest_max_payload_bytes = max(1024, int(os.environ.get("DIGEST_MAX_PAYLOAD_BYTES", "32000")))
        except ValueError:
            digest_max_payload_bytes = 32000

        try:
            digest_max_daily_calls = max(0, int(os.environ.get("DIGEST_MAX_DAILY_CALLS", "48")))
        except ValueError:
            digest_max_daily_calls = 48

        try:
            digest_max_daily_tokens = max(0, int(os.environ.get("DIGEST_MAX_DAILY_TOKENS", "100000")))
        except ValueError:
            digest_max_daily_tokens = 100000

        try:
            digest_circuit_breaker_threshold = max(1, int(os.environ.get("DIGEST_CIRCUIT_BREAKER_THRESHOLD", "3")))
        except ValueError:
            digest_circuit_breaker_threshold = 3

        try:
            digest_circuit_breaker_cooldown_seconds = max(
                0.0, float(os.environ.get("DIGEST_CIRCUIT_BREAKER_COOLDOWN_SECONDS", "300"))
            )
        except ValueError:
            digest_circuit_breaker_cooldown_seconds = 300.0

        raw_digest_interval = os.environ.get("DIGEST_INTERVAL_HOURS", "6.0")
        try:
            digest_interval_hours = float(raw_digest_interval)
            if digest_interval_hours <= 0:
                raise ValueError
        except ValueError:
            digest_interval_hours = 6.0

        raw_digest_tokens = os.environ.get("DIGEST_MAX_OUTPUT_TOKENS", "900")
        try:
            digest_max_output_tokens = int(raw_digest_tokens)
            if digest_max_output_tokens < 50:
                raise ValueError
        except ValueError:
            digest_max_output_tokens = 900

        raw_digest_cache_ttl = os.environ.get("DIGEST_CACHE_TTL_SECONDS", "300")
        try:
            digest_cache_ttl_seconds = float(raw_digest_cache_ttl)
            if digest_cache_ttl_seconds < 0:
                raise ValueError
        except ValueError:
            digest_cache_ttl_seconds = 300.0

        raw_digest_skip = os.environ.get("DIGEST_SKIP_UNCHANGED", "true").strip().lower()
        digest_skip_unchanged = raw_digest_skip in {"true", "1", "yes"}
        digest_webhook_url = os.environ.get("DIGEST_WEBHOOK_URL", "").strip()

        raw_digest_cd = os.environ.get("DIGEST_EVENT_COOLDOWN_SECONDS", "3600")
        try:
            digest_event_cooldown_seconds = float(raw_digest_cd)
            if digest_event_cooldown_seconds < 0:
                raise ValueError
        except ValueError:
            digest_event_cooldown_seconds = 3600.0

        return cls(
            prometheus_url=os.environ.get("PROMETHEUS_URL", "http://localhost:9090"),
            monitor_namespaces=namespaces,
            monitor_interval_seconds=monitor_interval,
            feature_store_path=os.environ.get("FEATURE_STORE_PATH", "/data/kubeguard.db"),
            feature_retention_days=retention_days,
            historical_memory_trend_lookback_seconds=hist_lookback,
            historical_memory_trend_weight=hist_weight,
            model_path=os.environ.get("MODEL_PATH", "/data/kubeguard-isolation-forest.joblib"),
            min_training_samples=min_samples,
            model_retrain_interval_seconds=retrain_interval,
            log_level=log_level,
            log_format=log_format,
            worker_health_timeout_seconds=health_timeout,
            alertmanager_url=os.environ.get(
                "ALERTMANAGER_URL", "http://kube-prometheus-stack-alertmanager.monitoring.svc:9093"
            ),
            incident_resolution_grace_seconds=grace_seconds,
            incident_retention_days=inc_retention,
            api_auth_enabled=api_auth_enabled,
            api_token=api_token,
            healing_enabled=healing_enabled,
            healing_dry_run=healing_dry_run,
            healing_require_high_risk=healing_require_high_risk,
            healing_min_incident_age_seconds=healing_min_age,
            healing_cooldown_seconds=healing_cooldown,
            healing_max_actions_per_hour=healing_max_hourly,
            healing_allowed_actions=healing_allowed_actions,
            healing_excluded_namespaces=healing_excluded_namespaces,
            healing_excluded_workloads=healing_excluded_workloads,
            webhook_enabled=webhook_enabled,
            webhook_url=webhook_url,
            webhook_method=webhook_method,
            webhook_headers=webhook_headers,
            webhook_timeout_seconds=webhook_timeout,
            webhook_secret=webhook_secret,
            database_backend=database_backend,
            database_host=database_host,
            database_port=database_port,
            database_name=database_name,
            database_user=database_user,
            database_password=database_password,
            database_sslmode=database_sslmode,
            database_pool_size=database_pool_size,
            database_max_overflow=database_max_overflow,
            replica_count=replica_count,
            ml_retraining_enabled=ml_retraining_enabled,
            ml_auto_promotion=ml_auto_promotion,
            ml_require_evaluation=ml_require_evaluation,
            ml_require_canary=ml_require_canary,
            ml_canary_duration_seconds=ml_canary_duration,
            ml_promotion_cooldown_seconds=ml_promotion_cooldown,
            ml_keep_versions=ml_keep_versions,
            fleet_enabled=fleet_enabled,
            fleet_role=fleet_role,
            fleet_hub_url=fleet_hub_url,
            fleet_cluster_id=fleet_cluster_id,
            fleet_cluster_name=fleet_cluster_name,
            fleet_region=fleet_region,
            fleet_environment=fleet_environment,
            fleet_heartbeat_interval_seconds=fleet_heartbeat_interval,
            fleet_offline_timeout_seconds=fleet_offline_timeout,
            fleet_sync_interval_seconds=fleet_sync_interval,
            fleet_batch_size=fleet_batch_size,
            fleet_max_buffer_events=fleet_max_buffer,
            fleet_retry_initial_delay_seconds=fleet_retry_initial,
            fleet_retry_max_delay_seconds=fleet_retry_max,
            fleet_auth_token=fleet_auth_token,
            fleet_model_distribution_enabled=fleet_model_distribution_enabled,
            fleet_policy_governance_enabled=fleet_policy_governance_enabled,
            fleet_rollout_auto_promotion=fleet_rollout_auto_promotion,
            digest_enabled=digest_enabled,
            llm_provider=llm_provider,
            gemini_api_key=gemini_api_key,
            gemini_model=gemini_model,
            gemini_base_url=gemini_base_url,
            openai_api_key=openai_api_key,
            openai_model=openai_model,
            openai_base_url=openai_base_url,
            anthropic_api_key=anthropic_api_key,
            anthropic_model=anthropic_model,
            anthropic_base_url=anthropic_base_url,
            digest_interval_hours=digest_interval_hours,
            digest_max_output_tokens=digest_max_output_tokens,
            digest_cache_ttl_seconds=digest_cache_ttl_seconds,
            digest_skip_unchanged=digest_skip_unchanged,
            digest_webhook_url=digest_webhook_url,
            digest_event_cooldown_seconds=digest_event_cooldown_seconds,
            digest_guardrails_enabled=digest_guardrails_enabled,
            digest_max_payload_bytes=digest_max_payload_bytes,
            digest_max_daily_calls=digest_max_daily_calls,
            digest_max_daily_tokens=digest_max_daily_tokens,
            digest_circuit_breaker_threshold=digest_circuit_breaker_threshold,
            digest_circuit_breaker_cooldown_seconds=digest_circuit_breaker_cooldown_seconds,
        )


    def log_summary(self, target_logger: logging.Logger = logger) -> None:
        """Log a safe, non-sensitive summary of application configuration."""
        target_logger.info("KubeGuard Configuration Summary:")
        target_logger.info(f"  Prometheus URL           : {self.prometheus_url}")
        target_logger.info(f"  Alertmanager URL         : {self.alertmanager_url}")
        target_logger.info(f"  Monitoring Interval      : {self.monitor_interval_seconds}s")
        target_logger.info(f"  Monitoring Namespaces    : {','.join(self.monitor_namespaces)}")
        target_logger.info(f"  Database Backend         : {self.database_backend} (Replicas: {self.replica_count})")
        if self.database_backend == "postgresql":
            target_logger.info(f"  PostgreSQL Host/Port/DB  : {self.database_host}:{self.database_port}/{self.database_name}")
        else:
            target_logger.info(f"  Feature Store Path       : {self.feature_store_path}")
        target_logger.info(f"  Feature Retention Days   : {self.feature_retention_days} days")
        target_logger.info(f"  Model Path               : {self.model_path}")
        target_logger.info(f"  Minimum Training Samples : {self.min_training_samples}")
        target_logger.info(f"  Model Retrain Interval   : {self.model_retrain_interval_seconds}s")
        target_logger.info(f"  Incident Grace Period    : {self.incident_resolution_grace_seconds}s")
        target_logger.info(f"  Incident Retention       : {self.incident_retention_days} days")
        target_logger.info(f"  Log Level / Format       : {self.log_level} / {self.log_format}")
        target_logger.info(f"  Worker Health Timeout    : {self.worker_health_timeout_seconds}s")
        target_logger.info(f"  API Auth Enabled         : {self.api_auth_enabled} (Token: {'[CONFIGURED]' if self.api_token else '[NOT SET]'})")
        target_logger.info(f"  Healing Enabled          : {self.healing_enabled} (Dry-Run: {self.healing_dry_run})")
        target_logger.info(f"  Healing Cooldown / MaxHr : {self.healing_cooldown_seconds}s / {self.healing_max_actions_per_hour}")
        if self.webhook_enabled:
            target_logger.info(f"  Webhook Remediation      : Enabled ({self.webhook_url}) Secret: {'[CONFIGURED]' if self.webhook_secret else '[NOT SET]'})")
        if self.fleet_enabled:
            target_logger.info(f"  Fleet Synchronization    : Enabled (Role: {self.fleet_role}, Hub: {self.fleet_hub_url}) Token: {'[CONFIGURED]' if self.fleet_auth_token else '[NOT SET]'})")


