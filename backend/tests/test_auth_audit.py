"""F12 tests: AuditLog recording for login, login_failed, and logout."""

import models
from config import settings
from tests.test_auth import PASSWORD as COGNITO_PASSWORD, bearer, cognito, login as cognito_login, token_for as cognito_token_for  # noqa: F401
from tests.test_local_auth import PASSWORD as LOCAL_PASSWORD, add_user as add_local_user

TEST_LOCAL_SECRET = "test-local-secret-with-at-least-32-bytes"


def _assert_no_secrets_in_audit_rows(rows, secret_values):
    for row in rows:
        serialized = repr((row.before, row.after))
        for secret in secret_values:
            assert secret not in serialized
        for key in ("password", "token", "jti", "secret"):
            if row.after:
                assert not any(key in k.lower() for k in row.after)


def test_local_login_failed_known_unknown_disabled_and_logout_audited(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_BACKEND", "local")
    monkeypatch.setattr(settings, "LOCAL_AUTH_SECRET", TEST_LOCAL_SECRET)

    student = add_local_user(db_session, "student")
    disabled = add_local_user(db_session, "staff", active=False)

    # 1. Wrong password for known user
    assert client.post(
        "/api/v1/auth/login",
        json={"email": "student@example.test", "password": "WrongPassword1"},
        headers={"X-Forwarded-For": "198.51.100.1"},
    ).status_code == 401

    # 2. Unknown email
    assert client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.test", "password": "WrongPassword1"},
        headers={"X-Forwarded-For": "198.51.100.2"},
    ).status_code == 401

    # 3. Disabled account
    assert client.post(
        "/api/v1/auth/login",
        json={"email": "staff@example.test", "password": LOCAL_PASSWORD},
        headers={"X-Forwarded-For": "198.51.100.3"},
    ).status_code == 403

    # 4. Successful login
    ok = client.post(
        "/api/v1/auth/login",
        json={"email": "student@example.test", "password": LOCAL_PASSWORD},
        headers={"X-Forwarded-For": "198.51.100.4"},
    )
    assert ok.status_code == 200
    token = ok.json()["access_token"]

    # 5. Logout
    out = client.post(
        "/api/v1/auth/logout",
        headers={**bearer(token), "X-Forwarded-For": "198.51.100.4"},
    )
    assert out.status_code == 204

    logs = db_session.query(models.AuditLog).order_by(models.AuditLog.id.asc()).all()
    assert [(row.action, row.entity, row.user_id, row.entity_id) for row in logs] == [
        ("login_failed", "users", student.id, student.id),
        ("login_failed", "users", None, None),
        ("login_failed", "users", disabled.id, disabled.id),
        ("login", "users", student.id, student.id),
        ("logout", "users", student.id, student.id),
    ]
    assert logs[0].after["email"] == "student@example.test"
    assert logs[0].after["client_ip"] == "198.51.100.1"
    assert logs[1].after["email"] == "nobody@example.test"
    assert logs[2].after["reason"] == "Account is disabled"
    assert logs[3].after["role"] == "student"
    assert logs[3].after["auth_backend"] == "local"
    assert logs[4].after["email"] == "student@example.test"
    _assert_no_secrets_in_audit_rows(logs, [LOCAL_PASSWORD, "WrongPassword1", token])


def test_cognito_login_first_user_creation_failure_and_logout_audited(client, cognito, db_session):
    # Unknown/new Cognito failure before user row exists
    assert cognito_login(client, "student@example.test", "WrongPass").status_code == 401
    # First successful Cognito login creates User row -> db.flush() populates entity_id & user_id
    token = cognito_token_for(client, "student")
    student = db_session.query(models.User).filter_by(email="student@example.test").one()
    # Logout
    assert client.post("/api/v1/auth/logout", headers=bearer(token)).status_code == 204

    logs = db_session.query(models.AuditLog).order_by(models.AuditLog.id.asc()).all()
    assert [(row.action, row.entity, row.user_id, row.entity_id) for row in logs] == [
        ("login_failed", "users", None, None),
        ("login", "users", student.id, student.id),
        ("logout", "users", student.id, student.id),
    ]
    assert logs[1].after["auth_backend"] == "cognito"
    _assert_no_secrets_in_audit_rows(logs, [COGNITO_PASSWORD, "WrongPass", token])


def test_auth_audit_logs_visible_via_audit_logs_endpoint(client, cognito, db_session):
    staff_token = cognito_token_for(client, "staff")
    assert cognito_login(client, "unknown-user@example.test", "WrongPass").status_code == 401
    assert client.post("/api/v1/auth/logout", headers=bearer(staff_token)).status_code == 204

    admin_headers = bearer(cognito_token_for(client, "admin"))
    rows = client.get("/api/v1/audit-logs/?entity=users", headers=admin_headers).json()
    actions = [r["action"] for r in rows]
    assert {"login", "login_failed", "logout"} <= set(actions)

    # /audit-logs/users must ignore user_id=None login_failed rows without error
    users_res = client.get("/api/v1/audit-logs/users", headers=admin_headers)
    assert users_res.status_code == 200
    assert {u["email"] for u in users_res.json()} == {"staff@example.test", "admin@example.test"}
