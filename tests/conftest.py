# SPDX-License-Identifier: AGPL-3.0-or-later
import os
from pathlib import Path

import pytest

from bourbonapi import ingest
from bourbonapi.config import Settings
from bourbonapi.db import connect, init_db

from .fixtures import write_zips

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture(scope="session")
def loaded_db(tmp_path_factory) -> str:
    """A test database loaded with the fixtures. Its data is replaced."""
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL is not set")
    cache = tmp_path_factory.mktemp("cache")
    write_zips(cache)
    settings = Settings(
        database_url=TEST_DATABASE_URL, cache_dir=str(cache), legislatures=("16", "17")
    )
    with connect(TEST_DATABASE_URL) as conn:
        init_db(conn)
        ingest.run(conn, settings.legislatures, settings.source_urls, Path(cache), offline=True)
    return TEST_DATABASE_URL


@pytest.fixture(scope="session")
def client(loaded_db):
    from fastapi.testclient import TestClient

    from bourbonapi.app import create_app

    app = create_app(Settings(database_url=loaded_db, legislatures=("16", "17")))
    with TestClient(app) as c:
        yield c


@pytest.fixture
def conn(loaded_db):
    with connect(loaded_db) as c:
        yield c
