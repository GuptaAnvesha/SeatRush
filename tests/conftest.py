"""Test setup.

Tests run against real Postgres and Redis. A separate `<db>_test` database is
dropped, recreated and migrated with Alembic once per session, so the suite
also exercises the migrations and never touches seeded data. Redis tests use
logical database 15 for the same reason.
"""

import asyncio
import os

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy.engine import make_url

_DEFAULT_URL = "postgresql+asyncpg://seatrush:seatrush@localhost:5432/seatrush"
_base_url = make_url(os.environ.get("DATABASE_URL", _DEFAULT_URL))
TEST_DB = f"{_base_url.database}_test"

# These must be set before anything imports app.config.
os.environ["DATABASE_URL"] = _base_url.set(database=TEST_DB).render_as_string(hide_password=False)
_redis_base = os.environ.get("REDIS_URL", "redis://localhost:6379/0").rsplit("/", 1)[0]
os.environ["REDIS_URL"] = f"{_redis_base}/15"
os.environ["DB_POOL_TIMEOUT"] = "30"
os.environ["BOOKING_STRATEGY"] = "naive"
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["ADMISSION_REQUIRED"] = "false"
os.environ["MAX_CONCURRENCY"] = "1000"

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.db.models import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.orders import saga  # noqa: E402
from app.payments.client import ChargeResult, ChargeStatus  # noqa: E402
from app.redis.client import redis_client  # noqa: E402


async def _recreate_database() -> None:
    conn = await asyncpg.connect(
        user=_base_url.username,
        password=_base_url.password,
        host=_base_url.host,
        port=_base_url.port or 5432,
        database="postgres",
    )
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{TEST_DB}"')
    finally:
        await conn.close()


@pytest.fixture(scope="session", autouse=True)
def _database():
    asyncio.run(_recreate_database())
    command.upgrade(Config("alembic.ini"), "head")
    yield


@pytest_asyncio.fixture(scope="session", autouse=True)
async def _close_connections(_database):
    yield
    await redis_client.aclose()
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def _clean_state():
    yield
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    await redis_client.flushdb()


@pytest_asyncio.fixture
async def session():
    async with SessionLocal() as s:
        yield s


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


class FakePayments:
    """An in-process stand-in for the payment provider."""

    def __init__(self) -> None:
        self.mode = ChargeStatus.SUCCEEDED
        self.delay = 0.0
        self.refund_ok = True
        self.charges: dict[str, ChargeResult] = {}
        self.refunds: list[str] = []
        self.during_charge = None  # optional async callable, run mid-charge

    async def charge(self, reference: str, amount_cents: int) -> ChargeResult:
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.during_charge is not None:
            await self.during_charge()
        if self.mode == ChargeStatus.SUCCEEDED:
            result = ChargeResult(ChargeStatus.SUCCEEDED, f"fake_{reference[:8]}")
        else:
            result = ChargeResult(self.mode)
        self.charges[reference] = result
        return result

    async def lookup(self, reference: str) -> ChargeResult:
        return self.charges.get(reference, ChargeResult(ChargeStatus.FAILED))

    async def refund(self, reference: str) -> bool:
        if self.refund_ok:
            self.refunds.append(reference)
        return self.refund_ok

    async def aclose(self) -> None:
        pass


@pytest.fixture
def payments(monkeypatch) -> FakePayments:
    fake = FakePayments()
    monkeypatch.setattr(saga, "payment_client", fake)
    return fake
