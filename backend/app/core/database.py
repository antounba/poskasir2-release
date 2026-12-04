"""SQLAlchemy 2 engine, session factory, and locking helpers."""

from collections.abc import Generator
from typing import Any
from sqlalchemy import Select, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


def create_db_engine(database_url: str | None = None) -> Engine:
    """Create a SQLAlchemy engine configured for PostgreSQL or SQLite."""
    url = database_url or get_settings().DATABASE_URL
    if url.startswith("sqlite"):
        kwargs: dict[str, Any] = {"connect_args": {"check_same_thread": False}}
        if ":memory:" in url or "mode=memory" in url:
            kwargs["poolclass"] = StaticPool
        return create_engine(url, **kwargs)
    return create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=20)


engine = create_db_engine()
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """Yield a transactional SQLAlchemy session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def apply_row_lock(stmt: Select[Any], db: Session) -> Select[Any]:
    """Apply SELECT ... FOR UPDATE on dialects that support row-level locking."""
    dialect_name = db.bind.dialect.name if db.bind is not None else ""
    if dialect_name in {"postgresql", "mysql", "mariadb"}:
        return stmt.with_for_update()
    return stmt
