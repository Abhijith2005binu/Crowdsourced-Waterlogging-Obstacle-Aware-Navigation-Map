"""Pytest configuration + async fixtures for the SRP backend test suite.

The test database is a separate PostGIS database (``srp_test``) so CI can run
against the ``postgis/postgis`` service container without touching dev data.
"""

import os
from typing import AsyncGenerator

# ---------------------------------------------------------------------------
# Env must be set BEFORE importing app.main (it builds the engine at import).
# ---------------------------------------------------------------------------
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg2://srp:srp_password@localhost:5432/srp_test")
os.environ.setdefault("TEST_DATABASE_URL", os.environ["DATABASE_URL"])
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET", "test-secret-do-not-use-in-prod")
os.environ.setdefault("UPLOAD_DIR", "./backend/tests/uploads")

import asyncio  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from app.main import app, Base  # noqa: E402
from app.api.deps import get_session as dep_get_session  # noqa: E402

TEST_DATABASE_URL = os.environ["DATABASE_URL"]

test_engine = create_async_engine(TEST_DATABASE_URL, echo=False, pool_pre_ping=True)
TestSessionLocal = sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture(scope="session", autouse=True)
async def setup_test_db():
    """Create the PostGIS extension + all tables once per test session."""
    async with test_engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await test_engine.dispose()


@pytest.fixture
async def session() -> AsyncGenerator[AsyncSession, None]:
    """Yield a transactional session; truncate all tables after each test for
    full isolation (endpoints may commit internally, so rollback alone is not
    enough)."""
    async with TestSessionLocal() as sess:
        yield sess
        await sess.rollback()
        await sess.execute(
            text(
                "TRUNCATE TABLE users, road_edges, reports, hazard_clusters, "
                "hazard_audit_logs, refresh_tokens RESTART IDENTITY CASCADE"
            )
        )
        await sess.commit()


@pytest.fixture
async def client(session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """ASGI test client whose DB dependency is bound to the test session."""

    async def override_get_session():
        yield session

    app.dependency_overrides[dep_get_session] = override_get_session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    app.dependency_overrides.clear()
