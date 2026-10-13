"""KubeGuard CLI package."""

CLI_VERSION = "0.2.0"
CHART_APP_VERSION = "v1.1.0-phase35"

DEFAULT_NAMESPACE = "kubeguard"
DEFAULT_RELEASE = "kubeguard"
DEFAULT_CHART_PATH = "helm/kubeguard"
DEFAULT_PROMETHEUS_SVC = "kube-prometheus-stack-prometheus.monitoring.svc:9090"
DEFAULT_ALERTMANAGER_SVC = "kube-prometheus-stack-alertmanager.monitoring.svc:9093"
DEFAULT_ALERTMANAGER_NS = "monitoring"
