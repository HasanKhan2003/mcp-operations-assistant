"""Shared test fixtures.

``fixture_db`` builds the small fixture database once per test session using
the real build code. Tests that change data use ``writable_db``, a fresh copy
for each test, so they never affect one another.
"""

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import fixture_data  # noqa: E402
from hr_mcp.build_db import build  # noqa: E402


@pytest.fixture(scope="session")
def fixture_db(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("hrdb")
    raw = root / "raw"
    fixture_data.write_dumps(raw)
    out = root / "hr.db"
    build(raw, out, expected_counts=fixture_data.expected_counts())
    return out


@pytest.fixture
def writable_db(fixture_db, tmp_path) -> Path:
    copy = tmp_path / "hr.db"
    shutil.copy(fixture_db, copy)
    return copy
