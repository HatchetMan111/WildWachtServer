import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture
def settings(tmp_path):
    return Settings(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "wildwacht.sqlite3",
        media_dir=tmp_path / "data" / "media",
        static_dir=tmp_path / "static",
        workers=False,
        ai_enabled=True,
        ai_backend="mock",
        country="DEU",
        clip_enabled_default=False,
    )


@pytest.fixture
def app(settings):
    return create_app(settings, start_workers=False)


@pytest.fixture
def db(app):
    return app.state.db


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client
