"""python -m enterprise_search.cli <api|worker|scheduler|migrate|bootstrap|extractor>"""
import logging
import os
import signal
import sys
import threading
import time
from datetime import UTC, datetime

from enterprise_search.common.logging import configure_logging

log = logging.getLogger("enterprise_search")
LOOP_S = 30.0


def api() -> None:
    import uvicorn

    uvicorn.run("enterprise_search.api.app:create_app", factory=True, host="0.0.0.0", port=8000, access_log=False,  # noqa: S104 (container)
                proxy_headers=False, server_header=False, timeout_graceful_shutdown=20)


def worker() -> None:
    from enterprise_search.api.wiring import build_container
    from enterprise_search.ingestion.tasks import Runner, make_celery, register
    from enterprise_search.settings.config import get_settings

    s = get_settings()
    app = make_celery(s)

    def runner() -> Runner:
        return build_container(s).runner.run

    register(app, runner)
    app.worker_main(["worker", "--pool=threads", "--concurrency=2", "--loglevel=WARNING", "--without-gossip", "--without-mingle",
                     "--queues=ingest,delete,reindex,acl_update"])


def scheduler() -> None:
    from enterprise_search.api.wiring import build_container
    from enterprise_search.audit.privacy import maintain_audit
    from enterprise_search.common.aio import run_sync
    from enterprise_search.common.db.session import Database
    from enterprise_search.settings.config import get_settings
    from enterprise_search.sync.events import EventPump

    s = get_settings()
    c = build_container(s)
    maintenance = Database(s.maintenance_database_url.reveal(), pool_size=1, max_overflow=0) if s.maintenance_database_url else None
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    pumps: dict[str, EventPump] = {}
    last_day = None

    def republish() -> None:
        c.ledger.reap()
        for job_id, kind in c.ledger.due_unpublished():
            c.publish(job_id, kind)

    def watch() -> None:
        want = {x["id"] for x in c.connectors.list_sources() if x["event_enabled"] and x["type"] == "local_folder" and x["status"] == "enabled"}
        for sid in set(pumps) - want:
            pumps.pop(sid).stop()
        for sid in want - set(pumps):
            pumps[sid] = EventPump(c.sync, sid, c.connectors.connector(c.connectors.row(sid)).subscribe()).start()

    def daily() -> None:
        c.privacy.purge_conversations(int(c.settings.get("security.conversation_retention_days")))
        if maintenance:
            maintain_audit(maintenance, int(c.settings.get("security.audit_retention_days")))
        run_sync(c.versions.expire())
        with c.db.transaction() as conn:
            from sqlalchemy import text

            conn.execute(text("DELETE FROM ingestion_job WHERE state = 'succeeded' AND updated_at < now() - interval '7 days'"))
            conn.execute(text("DELETE FROM model_health WHERE checked_at < now() - interval '7 days'"))

    def step(name: str, fn: object) -> bool:
        try:
            fn()  # type: ignore[operator]
            return True
        except Exception:
            log.exception("scheduler step %s failed", name)
            return False

    while not stop.is_set():
        t0 = time.monotonic()
        step("models", lambda: run_sync(c.llm.check_all()))
        step("scan", c.sync.scan_due)
        step("jobs", republish)
        step("watch", watch)
        step("versions", c.versions.refresh_building)
        today = datetime.now(UTC).date()
        if today != last_day and step("daily", daily):
            last_day = today
        stop.wait(max(1.0, LOOP_S - (time.monotonic() - t0)))
    for p in pumps.values():
        p.stop()


def migrate() -> None:
    """Owner role only: schema, then the passwords of the two limited roles."""
    import psycopg
    from alembic import command
    from alembic.config import Config
    from psycopg import sql

    command.upgrade(Config(os.environ.get("ES_ALEMBIC_INI", "alembic.ini")), "head")
    url = os.environ["ES_MIGRATION_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(url) as conn:
        for role, var in (("es_app", "ES_APP_DB_PASSWORD"), ("es_maintenance", "ES_MAINTENANCE_DB_PASSWORD")):
            conn.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(os.environ[var])))
    log.info("database is up to date")


def bootstrap() -> None:
    from enterprise_search.api.bootstrap import seed
    from enterprise_search.api.wiring import build_container
    from enterprise_search.common.aio import run_sync
    from enterprise_search.settings.config import get_settings

    s = get_settings()
    c = build_container(s)
    r = run_sync(seed(c, s))
    log.info("bootstrap finished: accounts_created=%s models=%s index=%s", r.admin_created, r.models_registered, r.index_version)
    if c.versions.active() is None:
        sys.exit("The embedding model did not answer, so there is no search index yet. Run this step again.")


def extractor() -> None:
    from enterprise_search.ingestion.sandbox import make_server

    srv = make_server(os.environ.get("ES_EXTRACTOR_SOCKET", "/run/extractor/extract.sock"))
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=srv.shutdown).start())
    srv.serve_forever()


ROLES = {"api": api, "worker": worker, "scheduler": scheduler, "migrate": migrate, "bootstrap": bootstrap, "extractor": extractor}


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in ROLES:
        sys.exit(f"usage: python -m enterprise_search.cli <{'|'.join(ROLES)}>")
    configure_logging(os.environ.get("ES_LOG_LEVEL", "INFO"))
    ROLES[sys.argv[1]]()


if __name__ == "__main__":
    main()
