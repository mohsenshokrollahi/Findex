"""Prometheus metrics. Served on /metrics, which the proxy never routes to the outside."""
from prometheus_client import Counter, Gauge, Histogram

SEARCH_DURATION = Histogram("es_search_duration_seconds", "Search latency", buckets=(.05, .1, .25, .5, 1, 2, 3, 5, 10))
SEARCH_REQUESTS = Counter("es_search_requests_total", "Searches by outcome", ["outcome"])
INGEST_DOCUMENTS = Counter("es_ingest_documents_total", "Processed documents by outcome", ["outcome"])
QUEUE_DEPTH = Gauge("es_ingest_queue_depth", "Queued ingestion jobs")
FAILED_JOBS = Gauge("es_ingest_failed_jobs", "Failed ingestion jobs")
FRESHNESS = Gauge("es_index_freshness_seconds", "Age of the oldest queued job")
MODEL_REQUESTS = Counter("es_model_requests_total", "Model requests by outcome", ["model", "outcome"])
MODEL_TTFT = Gauge("es_model_ttft_ms", "Time to first token of the latest answer", ["model"])
MODEL_LATENCY = Histogram("es_model_latency_seconds", "Model request duration", ["model"])
MODEL_HEALTHY = Gauge("es_model_healthy", "1 when the latest health check passed", ["model"])
CPU = Gauge("es_service_cpu_percent", "Process CPU use")
MEMORY = Gauge("es_service_memory_bytes", "Process resident memory")
