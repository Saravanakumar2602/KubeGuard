"""KubeGuard CLI package."""

CLI_VERSION = "0.2.0"
CHART_APP_VERSION = "v1.1.0-phase35"

DEFAULT_NAMESPACE = "kubeguard"
DEFAULT_RELEASE = "kubeguard"
DEFAULT_CHART_PATH = "helm/kubeguard"
DEFAULT_OCI_CHART = "oci://ghcr.io/saravanakumar2602/charts/kubeguard"
DEFAULT_CHART_VERSION = "0.1.7"
DEFAULT_IMAGE_REPOSITORY = "ghcr.io/saravanakumar2602/kubeguard-prediction-service"
DEFAULT_IMAGE_TAG = "v1.1.0-phase35"

DEFAULT_PROMETHEUS_SVC = "kube-prometheus-stack-prometheus.monitoring.svc:9090"
DEFAULT_ALERTMANAGER_SVC = "kube-prometheus-stack-alertmanager.monitoring.svc:9093"
DEFAULT_ALERTMANAGER_NS = "monitoring"
