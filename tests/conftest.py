from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from querypilot.config import Settings
from querypilot.data.seed_db import create_database
from querypilot.tools import ReadOnlyDatabase, build_default_tools


@pytest.fixture(scope="session")
def db_path(tmp_path_factory) -> Path:
    return create_database(tmp_path_factory.mktemp("data") / "shop.db")


@pytest.fixture
def settings(db_path: Path, tmp_path: Path) -> Settings:
    return replace(
        Settings(), db_path=db_path, output_dir=tmp_path / "outputs", trace_dir=tmp_path / "traces"
    )


@pytest.fixture
def db(db_path: Path) -> ReadOnlyDatabase:
    return ReadOnlyDatabase(db_path, max_rows=10, timeout_s=1.0)


@pytest.fixture
def tools(settings: Settings):
    return build_default_tools(settings)
