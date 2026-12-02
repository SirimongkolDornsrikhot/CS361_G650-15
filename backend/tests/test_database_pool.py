"""Unit tests for SQLAlchemy engine pool configuration (F6)."""

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from config import Settings
from database import build_engine_options


def test_sqlite_memory_uses_static_pool_without_queue_pool_kwargs():
    opts = build_engine_options("sqlite://", Settings())
    assert opts == {
        "connect_args": {"check_same_thread": False},
        "poolclass": StaticPool,
    }
    for forbidden in ("pool_size", "max_overflow", "pool_pre_ping", "pool_recycle"):
        assert forbidden not in opts

    engine = create_engine("sqlite://", **opts)
    try:
        assert isinstance(engine.pool, StaticPool)
    finally:
        engine.dispose()


def test_sqlite_memory_alias_uses_static_pool():
    opts = build_engine_options("sqlite:///:memory:", Settings())
    assert opts["poolclass"] is StaticPool
    assert opts["connect_args"] == {"check_same_thread": False}
    assert "pool_size" not in opts


def test_sqlite_file_omits_static_pool_and_queue_pool_kwargs(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'local.db'}"
    opts = build_engine_options(db_url, Settings())
    assert opts == {"connect_args": {"check_same_thread": False}}
    engine = create_engine(db_url, **opts)
    engine.dispose()


def test_postgresql_uses_default_pool_settings():
    opts = build_engine_options("postgresql+psycopg2://user:pass@localhost:5432/pcsms", Settings())
    assert opts == {
        "pool_size": 10,
        "max_overflow": 10,
        "pool_pre_ping": True,
        "pool_recycle": 1800,
    }


def test_postgresql_respects_env_pool_overrides(monkeypatch):
    monkeypatch.setenv("DB_POOL_SIZE", "16")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "4")
    monkeypatch.setenv("DB_POOL_PRE_PING", "false")
    monkeypatch.setenv("DB_POOL_RECYCLE", "600")

    custom = Settings()
    opts = build_engine_options("postgresql://user:pass@localhost:5432/pcsms", custom)
    assert opts == {
        "pool_size": 16,
        "max_overflow": 4,
        "pool_pre_ping": False,
        "pool_recycle": 600,
    }
