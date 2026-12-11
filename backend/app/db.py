from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import DateTime, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.types import TypeDecorator

from app.config import settings



def engine_options(url: str, hosted: bool) -> dict:
    if url.startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}, "pool_pre_ping": True}
    # No server-side prepared statements, so a transaction-mode connection pooler (Supabase's) works.
    options = {"connect_args": {"prepare_threshold": None}, "pool_pre_ping": True}
    if hosted:
        options["poolclass"] = NullPool  # serverless instances come and go: let the pooler do the pooling
    return options


engine = create_engine(settings.database_url, **engine_options(settings.database_url, settings.vercel))
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class UTCDateTime(TypeDecorator):
    """Always timezone-aware UTC, even on SQLite (which drops tzinfo)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value

    def process_result_value(self, value: datetime | None, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@contextmanager
def try_advisory_lock(key: int) -> Iterator[bool]:
    """Yields True if this process got the lock, False if another holds it. Postgres only: a transaction-level
    advisory lock held on its own connection, so commits in the body don't release it, and it also works behind a
    transaction-mode pooler. Elsewhere, such as SQLite in development, there is a single process: always True."""
    if engine.dialect.name != "postgresql":
        yield True
        return
    with engine.connect() as conn, conn.begin():  # the lock goes when this transaction ends
        yield bool(conn.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": key}).scalar())


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
