"""Pytest configuration and shared fixtures for task-queue-system tests."""

from __future__ import annotations

import pytest
import pytest_asyncio
from pathlib import Path
from typing import AsyncGenerator, Generator

import fakeredis
from fakeredis import FakeStrictRedis

from src.core.database import SyncSessionLocal, engine


# ---------------------------------------------------------------------------
# pytest-asyncio mode
# ---------------------------------------------------------------------------

pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# Async engine disposal (Windows ProactorEventLoop safety)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture(autouse=True)
async def _dispose_async_engine() -> AsyncGenerator[None, None]:
    """Dispose the global async engine at the end of each test's event loop.

    pytest-asyncio creates a new event loop per test. Pooled asyncpg
    connections bound to a loop that is already closed raise
    RuntimeError('Event loop is closed') on Windows (ProactorEventLoop)
    during teardown; disposing inside the owning loop closes them cleanly.
    """
    yield
    await engine.dispose()


# ---------------------------------------------------------------------------
# Temporary directories for storage service tests
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_dirs(tmp_path: Path) -> Generator[tuple[Path, Path], None, None]:
    """Create temporary upload/output directories and monkeypatch settings."""
    upload_dir = tmp_path / "uploads"
    output_dir = tmp_path / "outputs"
    upload_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    import src.core.config as config_module

    original_upload = config_module.settings.tmp_upload_dir
    original_output = config_module.settings.tmp_output_dir
    config_module.settings.tmp_upload_dir = str(upload_dir)
    config_module.settings.tmp_output_dir = str(output_dir)

    yield upload_dir, output_dir

    config_module.settings.tmp_upload_dir = original_upload
    config_module.settings.tmp_output_dir = original_output


# ---------------------------------------------------------------------------
# Fake Redis for Celery broker in unit tests
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_redis() -> Generator[FakeStrictRedis, None, None]:
    """Return a fakeredis instance for tests that need a Redis-like backend."""
    server = fakeredis.FakeServer()
    client = FakeStrictRedis(server=server)
    yield client


# ---------------------------------------------------------------------------
# DB session fixtures (sync) for metrics_service tests
# ---------------------------------------------------------------------------


@pytest.fixture
def sync_db_session() -> Generator[object, None, None]:
    """Yield a SQLAlchemy sync Session bound to a real database.

    Uses the same engine as get_sync_worker_db so tests can write to the
    real PostgreSQL (must be running via podman compose).
    """
    session = SyncSessionLocal()
    try:
        yield session
        session.rollback()
    finally:
        session.close()


# ---------------------------------------------------------------------------
# DB session fixtures (async) for audit_service tests
# ---------------------------------------------------------------------------


@pytest.fixture
async def async_db_session() -> AsyncGenerator[object, None]:
    """Yield an async SQLAlchemy AsyncSession for audit_service tests."""
    from src.core.database import SessionLocal as AsyncSessionLocal

    session = AsyncSessionLocal()
    try:
        yield session
        await session.rollback()
    finally:
        await session.close()


# ---------------------------------------------------------------------------
# Celery app with fakeredis broker for task tests
# ---------------------------------------------------------------------------


@pytest.fixture
def celery_app_fakeredis(fake_redis: FakeStrictRedis):
    """Create a Celery app configured with fakeredis as broker and backend."""
    from celery import Celery

    app = Celery("test_queue_system")
    app.conf.update(
        broker_url="fakeredis://",
        result_backend="fakeredis://",
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        task_max_retries=3,
        task_default_queue="default",
        timezone="UTC",
        enable_utc=True,
    )
    return app
