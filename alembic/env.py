import os

from alembic import context
from sqlalchemy import create_engine

from enterprise_search.common.db.schema import metadata

url = os.environ.get("ES_MIGRATION_DATABASE_URL") or os.environ["ES_DATABASE_URL"]


def include_object(obj, name, type_, reflected, compare_to):  # type: ignore[no-untyped-def]
    # audit_log and its partitions are managed by raw SQL in migrations
    if type_ == "table" and (name == "audit_log" or name.startswith("audit_log_")):
        return False
    return True


def run() -> None:
    if context.is_offline_mode():
        context.configure(url=url, target_metadata=metadata, literal_binds=True, include_object=include_object)
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = create_engine(url)
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=metadata, include_object=include_object)
        with context.begin_transaction():
            context.run_migrations()


run()
