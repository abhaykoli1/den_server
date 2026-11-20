import asyncio
import os

os.environ["RD_SKIP_DOTENV"] = "1"

import pytest
from fastapi.testclient import TestClient

from app import db as db_mod
from app.config import settings
from app.main import app


@pytest.fixture
def api_client(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "APP_ENV", "test")
    monkeypatch.setattr(settings, "MONGODB_URI", "mongomock://test")
    monkeypatch.setattr(settings, "AUTH_DEV_MODE", True)
    monkeypatch.setattr(settings, "AUTH_DISABLED", False)
    monkeypatch.setattr(settings, "JWT_SECRET", "test-secret-with-more-than-32-characters")
    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SNAPSHOT_DISABLED", "1")
    asyncio.run(db_mod.reset_db_for_tests())

    try:
        with TestClient(app) as client:
            yield client
    finally:
        asyncio.run(db_mod.reset_db_for_tests())
