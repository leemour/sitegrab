import os
import tempfile

_db_dir = tempfile.TemporaryDirectory()
os.environ["SITEGRAB_DATABASE_URL"] = f"sqlite+aiosqlite:///{_db_dir.name}/app.db"
# main.py reads the data home at import, before any fixture runs.
os.environ["SITEGRAB_DATA_DIR"] = f"{_db_dir.name}/data"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from main import app  # noqa: E402

from tests.local_site import LocalSite  # noqa: E402


@pytest.fixture(autouse=True)
def homes(monkeypatch, tmp_path):
    monkeypatch.setenv("SITEGRAB_DATA_DIR", str(tmp_path / "data-home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config-home"))
    return tmp_path


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def site():
    with LocalSite() as local:
        yield local
