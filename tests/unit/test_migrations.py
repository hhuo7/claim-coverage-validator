"""The Alembic migrations must build exactly the schema the ORM expects."""

from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine

from claim_validator.persistence.orm import Base

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def alembic_config(tmp_path: Path) -> tuple[Config, str]:
    path = tmp_path.as_posix()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{path}/migrated.db")
    return config, f"sqlite:///{path}/migrated.db"


def test_upgrade_matches_the_orm(alembic_config: tuple[Config, str]) -> None:
    config, sync_url = alembic_config
    command.upgrade(config, "head")
    engine = create_engine(sync_url)
    try:
        with engine.connect() as connection:
            diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    finally:
        engine.dispose()
    assert diff == []


def test_downgrade_removes_everything(alembic_config: tuple[Config, str]) -> None:
    config, sync_url = alembic_config
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    engine = create_engine(sync_url)
    try:
        with engine.connect() as connection:
            tables = set(connection.dialect.get_table_names(connection))
    finally:
        engine.dispose()
    assert tables <= {"alembic_version"}
