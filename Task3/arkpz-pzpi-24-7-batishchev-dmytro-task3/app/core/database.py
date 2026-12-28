"""Підключення до бази даних PostgreSQL через SQLAlchemy."""
from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    """Базовий клас для всіх ORM-моделей."""


def get_db() -> Iterator[Session]:
    """Залежність FastAPI: відкриває сесію БД на час обробки запиту."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
