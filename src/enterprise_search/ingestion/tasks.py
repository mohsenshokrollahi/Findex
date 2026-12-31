"""Celery wiring. Messages only wake a worker up; the PostgreSQL ledger decides what is done."""
import os
import socket
import ssl
from collections.abc import Callable
from typing import Any

from celery import Celery
from celery.signals import worker_process_init, worker_ready
from kombu.entity import Exchange, Queue

from enterprise_search.ingestion.ledger import KINDS
from enterprise_search.settings.config import Settings

TASK = "enterprise_search.run_job"
Runner = Callable[[str, str], tuple[str, float | None]]


def make_celery(s: Settings) -> Celery:
    app = Celery("enterprise_search", broker=s.rabbitmq_url.reveal() if s.rabbitmq_url else "memory://")
    app.conf.update(
        task_acks_late=True, task_ignore_result=True, worker_prefetch_multiplier=1, task_serializer="json",
        accept_content=["json"], task_queues=[Queue(k, Exchange("findex", type="direct"), routing_key=k, durable=True) for k in KINDS], broker_connection_retry_on_startup=True,
        broker_transport_options={"confirm_publish": True, "max_retries": 2, "interval_max": 0.5},
        worker_hijack_root_logger=False, worker_enable_remote_control=False)
    if s.rabbitmq_url and s.rabbitmq_url.reveal().startswith("amqps") and s.tls_ca_file:
        app.conf.broker_use_ssl = {"ca_certs": s.tls_ca_file, "cert_reqs": ssl.CERT_REQUIRED, "server_hostname": "rabbitmq"}
    return app


def publisher(app: Celery) -> Callable[..., None]:
    def publish(job_id: str, kind: str, delay: float | None = None) -> None:
        app.send_task(TASK, args=[job_id], queue=kind, countdown=delay, retry=False)
    return publish


def register(app: Celery, make_runner: Callable[[], Runner]) -> None:
    state: dict[str, Any] = {}

    def init(**_: Any) -> None:
        if state.get("pid") != os.getpid():
            state.update(pid=os.getpid(), run=make_runner())

    worker_process_init.connect(init, weak=False)
    worker_ready.connect(init, weak=False)

    @app.task(name=TASK)
    def run_job(job_id: str) -> None:
        init()
        st, delay = state["run"](job_id, f"{socket.gethostname()}:{os.getpid()}:{os.urandom(4).hex()}")
        if st == "queued" and delay:
            app.send_task(TASK, args=[job_id], queue="ingest", countdown=delay + 0.5, retry=False)
