"""Compact, token-optimized telemetry snapshot builder for Shift / Ops Digests."""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, List, Optional, Tuple


class DigestPayloadBuilder:
    """Aggregates pod risk, ML predictions, incidents, and healing state into a compact digest payload."""

    def __init__(self, orchestrator: Any, max_pods: int = 10, max_incidents: int = 10) -> None:
        self.orchestrator = orchestrator
        self.max_pods = max_pods
        self.max_incidents = max_incidents

    def build_snapshot(self, window_hours: float = 6.0, previous_avg_risk: Optional[float] = None) -> Dict[str, Any]:
        """Build a compact JSON-serializable snapshot of cluster health and predictions."""
        now = time.time()
        window_start = now - (window_hours * 3600.0)

        latest_features = self._collect_latest_features()
        pod_containers = self._collect_pod_containers()
        incidents_summary, ml_raw_scores = self._collect_incidents(window_start, now, pod_containers)
        pods_summary = self._collect_pod_scores(latest_features, ml_raw_scores, pod_containers, previous_avg_risk)
        healing_summary = self._collect_healing(window_start)
        model_summary = self._collect_model_info()

        return {
            "window_hours": window_hours,
            "pods": pods_summary,
            "predictions": model_summary,
            "incidents": incidents_summary,
            "healing": healing_summary,
        }

    def compute_fingerprint(self, snapshot: Dict[str, Any]) -> str:
        """Compute a deterministic SHA-256 fingerprint of cluster state to skip redundant AI calls."""
        canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _collect_latest_features(self) -> Dict[Tuple[str, str], Dict[str, float]]:
        """Fetch latest cpu_current / cpu_average per pod from FeatureStore."""
        latest: Dict[Tuple[str, str], Dict[str, float]] = {}
        store = getattr(self.orchestrator, "feature_store", None)
        if not store or not hasattr(store, "get_features"):
            return latest
        try:
            for feat in store.get_features():
                key = (feat.namespace, feat.pod)
                latest[key] = {
                    "cpu_cur": round(float(feat.cpu_current or 0.0), 4),
                    "cpu_avg": round(float(feat.cpu_average or 0.0), 4),
                }
        except Exception:
            pass
        return latest

    def _collect_pod_containers(self) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
        """Collect container names, images, and restart counts per pod via Kubernetes API with Prometheus fallback."""
        containers_map: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        namespaces = getattr(self.orchestrator.config, "monitor_namespaces", []) or ["demo"]

        # 1. Try Kubernetes CoreV1Api (accurate for multi-container pods + sidecars)
        try:
            from kubernetes import client, config as k8s_config

            try:
                k8s_config.load_incluster_config()
            except Exception:
                k8s_config.load_kube_config()

            v1 = client.CoreV1Api()
            for ns in namespaces:
                pod_list = v1.list_namespaced_pod(namespace=ns)
                for p in pod_list.items:
                    pod_name = p.metadata.name
                    status_by_name = {
                        cs.name: cs for cs in (getattr(p.status, "container_statuses", None) or [])
                    }
                    c_list: List[Dict[str, Any]] = []
                    for c in (getattr(p.spec, "containers", None) or []):
                        cs = status_by_name.get(c.name)
                        c_list.append({
                            "name": c.name,
                            "image": c.image,
                            "restarts": int(cs.restart_count) if cs else 0,
                            "ready": bool(cs.ready) if cs else False,
                        })
                    if c_list:
                        containers_map[(ns, pod_name)] = c_list
            if containers_map:
                return containers_map
        except Exception:
            pass

        # 2. Fallback to Prometheus container_cpu_usage_seconds_total labels
        prom_client = getattr(self.orchestrator, "client", None)
        if prom_client and hasattr(prom_client, "query"):
            for ns in namespaces:
                try:
                    data = prom_client.query(f'container_cpu_usage_seconds_total{{namespace="{ns}"}}')
                    for item in data.get("result", []):
                        m = item.get("metric", {})
                        pod_name = m.get("pod")
                        c_name = m.get("container")
                        image = m.get("image", "unknown")
                        if pod_name and c_name and c_name != "POD":
                            containers_map.setdefault((ns, pod_name), []).append({
                                "name": c_name,
                                "image": image,
                            })
                except Exception:
                    pass

        return containers_map

    def _collect_pod_scores(
        self,
        latest_features: Dict[Tuple[str, str], Dict[str, float]],
        ml_raw_scores: Dict[Tuple[str, str], str],
        pod_containers: Dict[Tuple[str, str], List[Dict[str, Any]]],
        previous_avg_risk: Optional[float],
    ) -> Dict[str, Any]:
        """Collect current pod risk scores, levels, overall trend, and latest resource trends."""
        from metrics import (
            kubeguard_pod_risk_score,
            kubeguard_pod_risk_level,
            kubeguard_pod_anomaly,
            kubeguard_pod_cpu_trend,
            kubeguard_pod_memory_trend_bytes_per_second,
            kubeguard_pod_restart_count,
        )

        pods: List[Dict[str, Any]] = []
        counts = {"HIGH": 0, "MEDIUM": 0, "LOW": 0}
        total_score = 0

        score_metrics = getattr(kubeguard_pod_risk_score, "_metrics", {})
        level_metrics = getattr(kubeguard_pod_risk_level, "_metrics", {})
        anomaly_metrics = getattr(kubeguard_pod_anomaly, "_metrics", {})
        cpu_trend_metrics = getattr(kubeguard_pod_cpu_trend, "_metrics", {})
        mem_trend_metrics = getattr(kubeguard_pod_memory_trend_bytes_per_second, "_metrics", {})
        restart_metrics = getattr(kubeguard_pod_restart_count, "_metrics", {})

        for (ns, pod_name), child in list(score_metrics.items()):
            try:
                score = round(float(child._value.get()))
            except Exception:
                score = 0

            total_score += score
            risk_level = "LOW"
            for lvl in ("HIGH", "MEDIUM", "LOW"):
                lvl_child = level_metrics.get((ns, pod_name, lvl))
                if lvl_child is not None:
                    try:
                        if float(lvl_child._value.get()) > 0:
                            risk_level = lvl
                            break
                    except Exception:
                        pass

            counts[risk_level] = counts.get(risk_level, 0) + 1

            is_anomaly = False
            anom_child = anomaly_metrics.get((ns, pod_name))
            if anom_child is not None:
                try:
                    is_anomaly = float(anom_child._value.get()) >= 1.0
                except Exception:
                    pass

            cpu_trend = 0.0
            ct_child = cpu_trend_metrics.get((ns, pod_name))
            if ct_child is not None:
                try:
                    cpu_trend = round(float(ct_child._value.get()), 6)
                except Exception:
                    pass

            mem_trend_bps = 0.0
            mt_child = mem_trend_metrics.get((ns, pod_name))
            if mt_child is not None:
                try:
                    mem_trend_bps = round(float(mt_child._value.get()), 1)
                except Exception:
                    pass

            restarts = 0
            rst_child = restart_metrics.get((ns, pod_name))
            if rst_child is not None:
                try:
                    restarts = int(float(rst_child._value.get()))
                except Exception:
                    pass

            pod_entry: Dict[str, Any] = {
                "ns": ns,
                "pod": pod_name,
                "risk": risk_level,
                "score": score,
                "anomaly": is_anomaly,
                "mem_bps": mem_trend_bps,
                "cpu_cps": cpu_trend,
                "restarts": restarts,
            }

            feat_info = latest_features.get((ns, pod_name))
            if feat_info:
                pod_entry["cpu_cur"] = feat_info["cpu_cur"]
                pod_entry["cpu_avg"] = feat_info["cpu_avg"]

            raw_anom = ml_raw_scores.get((ns, pod_name))
            if raw_anom is not None:
                pod_entry["ml_raw"] = raw_anom

            c_list = pod_containers.get((ns, pod_name))
            if c_list:
                pod_entry["containers"] = c_list

            # Explain how this pod's risk score was derived from signals
            parts: List[str] = []
            if is_anomaly:
                parts.append("ML anomaly (+40)")
            if mem_trend_bps > 1000.0:
                parts.append(f"memory growth {mem_trend_bps} B/s (+25)")
            if cpu_trend > 0.0001:
                parts.append(f"CPU trend {cpu_trend} c/s (+20)")
            elif feat_info and feat_info.get("cpu_cur", 0.0) >= 0.8:
                parts.append(f"high CPU {feat_info['cpu_cur']}c (+15)")
            if restarts >= 4:
                parts.append(f"{restarts} restarts (+15)")
            elif restarts >= 1:
                parts.append(f"{restarts} restart(s) (+5)")
            pod_entry["score_breakdown"] = " + ".join(parts) if parts else "healthy baseline (0)"

            pods.append(pod_entry)

        pods.sort(key=lambda p: (-p["score"], p["ns"], p["pod"]))
        avg_risk = round(total_score / len(pods), 2) if pods else 0.0
        risk_trend = "stable"
        avg_delta = 0.0
        if previous_avg_risk is not None:
            avg_delta = round(avg_risk - previous_avg_risk, 2)
            if avg_delta >= 2.0:
                risk_trend = "up"
            elif avg_delta <= -2.0:
                risk_trend = "down"

        score_terms = " + ".join(str(p["score"]) for p in pods)
        avg_formula = f"({score_terms}) / {len(pods)} = {avg_risk}" if pods else "0 pods = 0.0"

        return {
            "total": len(pods),
            "counts": counts,
            "avg_risk_score": avg_risk,
            "avg_risk_delta": avg_delta,
            "risk_trend": risk_trend,
            "avg_formula": avg_formula,
            "scoring_metrics": [
                "IsolationForest ML anomaly (+40, 11 CPU/memory/restart features)",
                "Memory growth trend >1000 B/s (+25)",
                "CPU trend & sustained usage (up to +30)",
                "Container restart count (+5 warning, +15+ critical)",
            ],
            "top_pods": pods[: self.max_pods],
        }

    def _collect_incidents(
        self,
        window_start: float,
        now: float,
        pod_containers: Dict[Tuple[str, str], List[Dict[str, Any]]],
    ) -> Tuple[Dict[str, Any], Dict[Tuple[str, str], str]]:
        """Collect active/resolved incidents, escalations, correlated alerts, and raw ML scores."""
        store = getattr(self.orchestrator, "incident_store", None)
        ml_raw_scores: Dict[Tuple[str, str], str] = {}
        if not store:
            return {"active": 0, "resolved_in_window": 0, "escalations": [], "items": []}, ml_raw_scores

        active_list = store.get_incidents(status="active", limit=self.max_incidents)
        resolved_list = store.get_incidents(status="resolved", limit=self.max_incidents)

        resolved_in_window = 0
        for inc in resolved_list:
            updated = getattr(inc, "updated_at", 0)
            if isinstance(updated, (int, float)) and updated >= window_start:
                resolved_in_window += 1

        items: List[Dict[str, Any]] = []
        escalations: List[str] = []

        for inc in active_list[: self.max_incidents]:
            signals = []
            for s in getattr(inc, "signals", []):
                sname = getattr(s, "signal_name", str(s))
                signals.append(sname)
                if sname == "ml_anomaly" and getattr(s, "value", None) is not None:
                    ml_raw_scores[(inc.namespace, inc.pod)] = str(s.value)

            alerts = [
                f"{getattr(a, 'alert_name', 'alert')}:{getattr(a, 'severity', 'unknown')}"
                for a in getattr(inc, "alerts", [])
            ]

            for ev in getattr(inc, "timeline", []):
                ev_type = getattr(ev, "event_type", "")
                if ev_type in ("risk_escalated", "risk_deescalated"):
                    escalations.append(f"{inc.namespace}/{inc.pod}: {getattr(ev, 'description', ev_type)}")

            created_ts = now
            if isinstance(inc.created_at, (int, float)):
                created_ts = float(inc.created_at)
            elif isinstance(inc.created_at, str):
                try:
                    import calendar
                    created_ts = float(calendar.timegm(time.strptime(inc.created_at, "%Y-%m-%dT%H:%M:%SZ")))
                except Exception:
                    created_ts = now

            inc_item: Dict[str, Any] = {
                "ns": inc.namespace,
                "pod": inc.pod,
                "risk": inc.risk_level,
                "score": inc.risk_score,
                "duration_m": max(0, round((now - created_ts) / 60.0)),
                "signals": signals,
                "alerts": alerts,
                "rec": inc.recommendation,
            }
            c_list = pod_containers.get((inc.namespace, inc.pod))
            if c_list:
                inc_item["containers"] = c_list
            items.append(inc_item)

        return {
            "active": len(active_list),
            "resolved_in_window": resolved_in_window,
            "escalations": escalations[:10],
            "items": items,
        }, ml_raw_scores

    def _collect_healing(self, window_start: float) -> Dict[str, Any]:
        """Collect auto-healing mode and recent attempts."""
        cfg = self.orchestrator.config
        mode = "DISABLED"
        if cfg.healing_enabled:
            mode = "DRY-RUN" if cfg.healing_dry_run else "ACTIVE"

        attempts_summary: List[Dict[str, Any]] = []
        store = getattr(self.orchestrator, "incident_store", None)
        if store and hasattr(store, "get_healing_attempts"):
            for a in store.get_healing_attempts(limit=20):
                req_at = a.get("requested_at", 0)
                if isinstance(req_at, (int, float)) and req_at >= window_start:
                    attempts_summary.append({
                        "pod": a.get("pod"),
                        "action": a.get("action"),
                        "status": a.get("status"),
                    })

        return {
            "mode": mode,
            "attempts_in_window": len(attempts_summary),
            "recent": attempts_summary[:5],
        }

    def _collect_model_info(self) -> Dict[str, Any]:
        """Collect ML model metadata and feature sample counts."""
        detector = self.orchestrator.detector
        feature_count = 0
        try:
            feature_count = self.orchestrator.feature_store.count_features()
        except Exception:
            pass

        return {
            "algorithm": "IsolationForest",
            "model_version": f"v{getattr(detector, 'model_version', 0)}",
            "source": getattr(detector, "model_source", "none"),
            "fitted": bool(getattr(detector, "is_fitted", False)),
            "feature_samples": feature_count,
        }
