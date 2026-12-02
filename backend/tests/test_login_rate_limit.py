"""F10 tests: proxy-aware DB-backed login rate limiting."""

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
import pytest
from sqlalchemy import create_engine, inspect
from starlette.requests import Request

import auth
from config import settings
import migrate_v6
import models
import rate_limit
from tests.test_auth import cognito  # noqa: F401
from tests.test_local_auth import PASSWORD as LOCAL_PASSWORD, add_user as add_local_user

TEST_LOCAL_SECRET = "test-local-secret-with-at-least-32-bytes"


def _make_request(headers=None, client_host="127.0.0.1"):
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/login",
        "headers": raw_headers,
        "client": (client_host, 12345) if client_host is not None else None,
    }
    return Request(scope)


def test_extract_client_ip_prefers_leftmost_xff_and_falls_back():
    req_xff = _make_request({"X-Forwarded-For": "203.0.113.10, 10.0.0.1, 172.17.0.1"}, "127.0.0.1")
    assert rate_limit.extract_client_ip(req_xff) == "203.0.113.10"

    req_empty_first = _make_request({"X-Forwarded-For": " , 198.51.100.7 , 10.0.0.2"}, "127.0.0.1")
    assert rate_limit.extract_client_ip(req_empty_first) == "198.51.100.7"

    req_sanitized = _make_request({"X-Forwarded-For": "198.51.100.9\r\n" + ("x" * 100)})
    extracted = rate_limit.extract_client_ip(req_sanitized)
    assert "\r" not in extracted and "\n" not in extracted
    assert len(extracted) == 64

    req_fallback = _make_request({}, "10.20.30.40")
    assert rate_limit.extract_client_ip(req_fallback) == "10.20.30.40"

    req_no_client = _make_request({}, None)
    assert rate_limit.extract_client_ip(req_no_client) == "unknown"


def test_local_login_blocks_on_6th_failure_and_does_not_extend_lockout(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_BACKEND", "local")
    monkeypatch.setattr(settings, "LOCAL_AUTH_SECRET", TEST_LOCAL_SECRET)
    add_local_user(db_session, "student")
    headers = {"X-Forwarded-For": "203.0.113.5, 10.0.0.1"}

    for _ in range(5):
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "student@example.test", "password": "WrongPassword1"},
            headers=headers,
        )
        assert resp.status_code == 401

    assert db_session.query(models.LoginAttempt).count() == 5

    # 6th attempt (even with valid password) is blocked with 429 + Retry-After
    blocked = client.post(
        "/api/v1/auth/login",
        json={"email": "student@example.test", "password": LOCAL_PASSWORD},
        headers=headers,
    )
    assert blocked.status_code == 429
    assert blocked.json()["detail"]
    retry_after = int(blocked.headers["Retry-After"])
    assert 1 <= retry_after <= settings.AUTH_LOGIN_WINDOW_SECONDS

    # 429 must NOT insert another LoginAttempt row (no lockout extension)
    assert db_session.query(models.LoginAttempt).count() == 5


def test_cognito_login_rate_limit_parity(client, cognito, db_session, monkeypatch):
    calls = 0
    original_client = auth.cognito_client()

    class SpyCognito:
        def initiate_auth(self, **kwargs):
            nonlocal calls
            calls += 1
            return original_client.initiate_auth(**kwargs)

    monkeypatch.setattr(auth, "cognito_client", lambda: SpyCognito())
    headers = {"X-Forwarded-For": "198.51.100.4"}

    for _ in range(5):
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "student@example.test", "password": "bad-password"},
            headers=headers,
        )
        assert resp.status_code == 401

    blocked = client.post(
        "/api/v1/auth/login",
        json={"email": "student@example.test", "password": "bad-password"},
        headers=headers,
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    assert calls == 5


def test_rate_limit_isolates_by_client_ip_and_email(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_BACKEND", "local")
    monkeypatch.setattr(settings, "LOCAL_AUTH_SECRET", TEST_LOCAL_SECRET)
    add_local_user(db_session, "student")
    add_local_user(db_session, "staff")

    for _ in range(5):
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "student@example.test", "password": "WrongPassword1"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert resp.status_code == 401

    assert client.post(
        "/api/v1/auth/login",
        json={"email": "student@example.test", "password": "WrongPassword1"},
        headers={"X-Forwarded-For": "203.0.113.10"},
    ).status_code == 429

    # Different IP for same email is NOT blocked
    assert client.post(
        "/api/v1/auth/login",
        json={"email": "student@example.test", "password": LOCAL_PASSWORD},
        headers={"X-Forwarded-For": "203.0.113.11"},
    ).status_code == 200

    # Different email from same IP is NOT blocked
    assert client.post(
        "/api/v1/auth/login",
        json={"email": "staff@example.test", "password": LOCAL_PASSWORD},
        headers={"X-Forwarded-For": "203.0.113.10"},
    ).status_code == 200


def test_window_expiry_and_naive_sqlite_datetimes(db_session):
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
    # Naive datetimes simulating SQLite storage 10s ago -> blocked with Retry-After ~50s
    naive_recent = datetime(2026, 12, 1, 11, 59, 50)
    for _ in range(5):
        db_session.add(
            models.LoginAttempt(
                client_ip="192.0.2.5",
                email="student@example.test",
                success=False,
                created_at=naive_recent,
            )
        )
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        rate_limit.check_login_rate_limit(db_session, "192.0.2.5", "student@example.test", now=now)
    assert exc_info.value.status_code == 429
    assert int(exc_info.value.headers["Retry-After"]) == 50

    # Advance past 60s window -> expired attempts are pruned and check passes
    after_window = now + timedelta(seconds=61)
    rate_limit.check_login_rate_limit(db_session, "192.0.2.5", "student@example.test", now=after_window)
    db_session.commit()
    assert db_session.query(models.LoginAttempt).count() == 0


def test_locust_burst_valid_logins_do_not_trigger_429(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_BACKEND", "local")
    monkeypatch.setattr(settings, "LOCAL_AUTH_SECRET", TEST_LOCAL_SECRET)
    add_local_user(db_session, "student")
    headers = {"X-Forwarded-For": "203.0.113.77"}

    for _ in range(80):
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "student@example.test", "password": LOCAL_PASSWORD},
            headers=headers,
        )
        assert resp.status_code == 200

    # When AUTH_LOGIN_RATE_LIMIT is lowered, burst limit triggers 429 on valid logins too
    monkeypatch.setattr(settings, "AUTH_LOGIN_RATE_LIMIT", 5)
    rate_limit.reset_login_rate_limits(db_session)
    for _ in range(5):
        assert client.post(
            "/api/v1/auth/login",
            json={"email": "student@example.test", "password": LOCAL_PASSWORD},
            headers=headers,
        ).status_code == 200

    burst_blocked = client.post(
        "/api/v1/auth/login",
        json={"email": "student@example.test", "password": LOCAL_PASSWORD},
        headers=headers,
    )
    assert burst_blocked.status_code == 429
    assert int(burst_blocked.headers["Retry-After"]) >= 1


def test_ci_e2e_sequence_does_not_trigger_429(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_BACKEND", "local")
    monkeypatch.setattr(settings, "LOCAL_AUTH_SECRET", TEST_LOCAL_SECRET)
    for role in models.ROLES:
        add_local_user(db_session, role)

    for role in models.ROLES:
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": f"{role}@example.test", "password": LOCAL_PASSWORD},
        )
        assert resp.status_code == 200

    wrong = client.post(
        "/api/v1/auth/login",
        json={"email": "student@example.test", "password": "WrongPassword1"},
    )
    assert wrong.status_code == 401


def test_503_unconfigured_auth_does_not_record_attempt(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_BACKEND", "local")
    monkeypatch.setattr(settings, "LOCAL_AUTH_SECRET", "")
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "student@example.test", "password": LOCAL_PASSWORD},
    )
    assert resp.status_code == 503
    assert db_session.query(models.LoginAttempt).count() == 0


def test_migrate_v6_idempotently_creates_login_attempts_table_and_indexes(tmp_path):
    assert len(migrate_v6.V6_INDEXES) == 20
    engine = create_engine(f"sqlite:///{tmp_path / 'v6_login_attempts.db'}")
    try:
        migrate_v6.migrate(engine)
        migrate_v6.migrate(engine)
        inspector = inspect(engine)
        assert inspector.has_table("login_attempts")
        index_names = {idx["name"] for idx in inspector.get_indexes("login_attempts")}
        assert "ix_login_attempts_ip_created_at" in index_names
        assert "ix_login_attempts_ip_email_created_at" in index_names
        assert "ix_login_attempts_created_at" in index_names
    finally:
        engine.dispose()
