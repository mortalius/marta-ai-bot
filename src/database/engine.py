"""
Database engine factories for async (bot) and sync (admin) usage.

This module provides factory functions that create SQLAlchemy engines
and session factories for PostgreSQL connections.

- Async: asyncpg driver for the main bot application
- Sync: psycopg2 driver for the Flask admin dashboard
"""

from sqlalchemy.ext.asyncio import (
    create_async_engine,
    async_sessionmaker,
    AsyncSession,
    AsyncEngine,
)
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.engine import Engine


def create_async_db(database_url: str) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Create async engine and session factory.

    Args:
        database_url: PostgreSQL connection string,
            e.g. 'postgresql+asyncpg://user:pass@host:5432/dbname'

    Returns:
        Tuple of (async_engine, async_session_factory).
    """
    engine = create_async_engine(
        database_url,
        pool_size=10,
        max_overflow=20,
        pool_timeout=30,
        pool_recycle=1800,
        echo=False,
        connect_args={"command_timeout": 10},
    )
    session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    return engine, session_factory


def create_sync_db(database_url: str) -> tuple[Engine, sessionmaker[Session]]:
    """Create sync engine for admin Flask routes.

    Args:
        database_url: PostgreSQL connection string,
            e.g. 'postgresql+psycopg2://user:pass@host:5432/dbname'

    Returns:
        Tuple of (sync_engine, sync_session_factory).
    """
    engine = create_engine(
        database_url,
        pool_size=3,
        max_overflow=5,
        pool_timeout=10,
        pool_recycle=1800,
        echo=False,
    )
    session_factory = sessionmaker(bind=engine)
    return engine, session_factory
