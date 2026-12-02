"""Shared backend test isolation.

Tests default to an in-memory SQLite database, never the developer's app.db.
CI can exercise PostgreSQL by setting TEST_DATABASE_URL explicitly.
"""

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url


# This must be set before importing database/main because settings and the
# SQLAlchemy engine are created at module import time.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "sqlite://")
os.environ["STORAGE_BACKEND"] = "local"
os.environ["CORS_ORIGINS"] = "http://localhost:3000,http://localhost:3001"
test_url = make_url(os.environ["DATABASE_URL"])
if test_url.get_backend_name() != "sqlite" and not (test_url.database or "").endswith("_test"):
    raise RuntimeError("Destructive tests require a dedicated database ending in _test")

from sqlalchemy import event  # noqa: E402
from cache import clear_activities_cache  # noqa: E402
from database import Base, SessionLocal, engine  # noqa: E402
from main import app  # noqa: E402
from rate_limit import reset_login_rate_limits  # noqa: E402


@pytest.fixture(scope="function", autouse=True)
def setup_database(tmp_path, monkeypatch):
    clear_activities_cache()
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        reset_login_rate_limits(db)
    monkeypatch.setattr("config.settings.LOCAL_STORAGE_DIR", str(tmp_path))
    try:
        yield
    finally:
        clear_activities_cache()
        with SessionLocal() as db:
            reset_login_rate_limits(db)
        Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def db_session():
    db = SessionLocal()
    event.listen(db, "after_commit", lambda _session: clear_activities_cache())
    try:
        yield db
    finally:
        db.close()


@pytest.fixture()
def client():
    return TestClient(app)
