from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from claim_validator.config import Settings
from claim_validator.main import create_app
from claim_validator.persistence.db import Database
from claim_validator.persistence.orm import Base
from tests import builders
from tests.fakes import FakeLLMClient, sample_llm


@pytest.fixture(scope="session", autouse=True)
def _built_samples() -> None:
    """Build the cached sample objects outside any running event loop."""
    builders.sample_policy()
    for key in "abc":
        builders.sample_facts(key)


@pytest.fixture
def llm() -> FakeLLMClient:
    return sample_llm()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=f"sqlite+aiosqlite:///{tmp_path.as_posix()}/test.db",
        llm_model="fake/assessor",
        challenger_model="fake/challenger",
    )


@pytest.fixture
async def db(settings: Settings) -> AsyncIterator[Database]:
    database = Database(settings.database_url)
    async with database.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield database
    await database.dispose()


@pytest.fixture
def app(settings: Settings, llm: FakeLLMClient, db: Database) -> FastAPI:
    return create_app(settings=settings, llm=llm, db=db)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
