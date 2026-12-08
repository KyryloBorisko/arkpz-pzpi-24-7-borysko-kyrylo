"""Межі транзакцій та закриття Session/пулу з'єднань."""
from contextlib import contextmanager
from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, sessionmaker

from .config import database_url


def make_engine(url: URL):
    return create_engine(
        url, pool_pre_ping=True, hide_parameters=True,
        connect_args={
            "connect_timeout": 5,
            "options": "-c timezone=UTC -c client_encoding=UTF8 -c search_path=public",
        },
    )


class Database:
    def __init__(self, url: URL | None = None):
        self.engine = make_engine(url if url is not None else database_url())
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        """Commit лише після успіху; при помилці rollback, завжди close."""
        with self.sessions.begin() as session:
            yield session

    def close(self) -> None:
        self.engine.dispose()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
