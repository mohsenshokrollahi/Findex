"""One small wrapper around a SQLAlchemy engine: every unit of work is a transaction."""
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, create_engine


class Database:
    def __init__(self, url: str, *, pool_size: int = 5, max_overflow: int = 5) -> None:
        self.engine = create_engine(url, pool_size=pool_size, max_overflow=max_overflow, pool_pre_ping=True,
                                    pool_recycle=1800, connect_args={"connect_timeout": 5})

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        with self.engine.begin() as conn:
            yield conn

    def dispose(self) -> None:
        self.engine.dispose()
