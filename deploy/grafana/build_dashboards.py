"""Generate the four Grafana dashboards: python deploy/grafana/build_dashboards.py (R22.7)."""
import json
from pathlib import Path

OUT = Path(__file__).parent / "dashboards"
TIME_OPTIONS = ["5m", "15m", "1h", "6h", "12h", "24h", "2d", "7d", "14d", "30d"]  # 5 minutes to 30 days
DS = {"type": "prometheus", "uid": "prometheus"}


def panel(i: int, title: str, exprs: list[tuple[str, str]], unit: str = "short", kind: str = "timeseries",
          x: int = 0, y: int = 0) -> dict:
    return {"id": i, "title": title, "type": kind, "datasource": DS, "gridPos": {"h": 8, "w": 12, "x": x, "y": y},
            "fieldConfig": {"defaults": {"unit": unit}, "overrides": []},
            "targets": [{"expr": e, "legendFormat": legend, "refId": chr(65 + n), "datasource": DS}
                        for n, (e, legend) in enumerate(exprs)]}


def dashboard(uid: str, title: str, panels: list[dict]) -> dict:
    for n, p in enumerate(panels):
        p["gridPos"]["x"], p["gridPos"]["y"] = (n % 2) * 12, (n // 2) * 8
    return {"uid": uid, "title": title, "schemaVersion": 39, "version": 1, "refresh": "30s", "editable": False,
            "time": {"from": "now-1h", "to": "now"}, "timepicker": {"time_options": TIME_OPTIONS, "refresh_intervals": ["15s", "30s", "1m", "5m"]},
            "tags": ["enterprise-search"], "templating": {"list": []}, "panels": panels}


def q(p: float, metric: str, by: str = "") -> str:
    return f"histogram_quantile({p}, sum by (le{by}) (rate({metric}_bucket[5m])))"


def build() -> dict[str, dict]:
    search = dashboard("es-search", "Search performance", [
        panel(1, "Search latency p50", [(q(0.5, "es_search_duration_seconds"), "p50")], "s"),
        panel(2, "Search latency p95", [(q(0.95, "es_search_duration_seconds"), "p95")], "s"),
        panel(3, "Search latency p99", [(q(0.99, "es_search_duration_seconds"), "p99")], "s"),
        panel(4, "Query volume", [("sum(rate(es_search_requests_total[5m]))", "queries/s")], "ops"),
        panel(5, "Error rate", [('100 * sum(rate(es_search_requests_total{outcome="error"}[5m])) / sum(rate(es_search_requests_total[5m]))', "error %")], "percent"),
    ])
    ingest = dashboard("es-ingestion", "Ingestion status", [
        panel(1, "Indexing throughput", [("sum(rate(es_ingest_documents_total[5m]))", "documents/s")], "ops"),
        panel(2, "Indexing queue depth", [("es_ingest_queue_depth", "queued")]),
        panel(3, "Failed ingestion jobs", [("es_ingest_failed_jobs", "failed")]),
        panel(4, "Index freshness", [("es_index_freshness_seconds", "seconds since last update")], "s"),
        panel(5, "Ingestion failure rate", [('100 * sum(rate(es_ingest_documents_total{outcome="failed"}[5m])) / sum(rate(es_ingest_documents_total[5m]))', "failure %")], "percent"),
    ])
    model = dashboard("es-models", "Model performance", [
        panel(1, "Requests per model", [("es_model_requests_total", "{{model}}")]),
        panel(2, "Latency p50", [(q(0.5, "es_model_latency_seconds", ", model"), "{{model}}")], "s"),
        panel(3, "Latency p95", [(q(0.95, "es_model_latency_seconds", ", model"), "{{model}}")], "s"),
        panel(4, "Latency p99", [(q(0.99, "es_model_latency_seconds", ", model"), "{{model}}")], "s"),
        panel(5, "Tokens per second", [("es_model_tokens_per_second", "{{model}}")]),
        panel(6, "Time to first token", [("es_model_ttft_ms", "{{model}}")], "ms"),
        panel(7, "GPU utilization", [("es_model_gpu_utilization_percent", "{{model}}")], "percent"),
        panel(8, "GPU memory used", [("es_model_gpu_memory_bytes", "{{model}}")], "bytes"),
        panel(9, "Model error rate (5 min)", [("es_model_error_rate_percent", "{{model}}")], "percent"),
        panel(10, "Model health", [("es_model_healthy", "{{model}}")]),
    ])
    res = dashboard("es-resources", "Resource utilization", [
        panel(1, "CPU utilization", [("es_service_cpu_percent", "{{service}}")], "percent"),
        panel(2, "Memory used", [("es_service_memory_bytes", "{{service}}")], "bytes"),
        panel(3, "Disk used", [("es_service_disk_used_bytes", "{{service}}")], "bytes"),
        panel(4, "Network sent", [("rate(es_service_network_sent_bytes[5m])", "{{service}}")], "Bps"),
        panel(5, "Network received", [("rate(es_service_network_received_bytes[5m])", "{{service}}")], "Bps"),
    ])
    return {"search-performance": search, "ingestion-status": ingest, "model-performance": model, "resource-utilization": res}


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, d in build().items():
        (OUT / f"{name}.json").write_text(json.dumps(d, indent=2) + "\n")
    print("wrote", len(build()), "dashboards")
