"""F11 tests: structured JSON logging, X-Request-ID middleware, CORS expose headers, and 500 logging."""

import json
import logging
import uuid

from fastapi.testclient import TestClient

import logging_config
from main import app


def test_sanitize_request_id_accepts_valid_and_rejects_malicious():
    assert logging_config.sanitize_request_id("req-abc_1.2") == "req-abc_1.2"
    assert logging_config.sanitize_request_id("  corr-42  ") == "corr-42"

    for bad in (None, "", "   ", "a" * 65, "bad\nline", "bad\rline", "bad space", "semi;colon"):
        sanitized = logging_config.sanitize_request_id(bad)
        parsed = uuid.UUID(sanitized)
        assert parsed.version == 4


def test_request_id_echo_generation_json_logging_and_caplog(client, caplog, capsys):
    caplog.set_level(logging.INFO, logger="pcsms")

    res_echo = client.get("/api/v1/health", headers={"X-Request-ID": "trace-abc-123"})
    assert res_echo.status_code == 200
    assert res_echo.headers["X-Request-ID"] == "trace-abc-123"

    res_gen = client.get("/api/v1/health", headers={"X-Request-ID": "invalid value!"})
    assert res_gen.status_code == 200
    generated = res_gen.headers["X-Request-ID"]
    assert uuid.UUID(generated).version == 4

    captured_lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    parsed_logs = [json.loads(line) for line in captured_lines]
    matching = [entry for entry in parsed_logs if entry.get("request_id") == "trace-abc-123"]
    assert matching, parsed_logs
    entry = matching[-1]
    assert entry["level"] == "INFO"
    assert entry["logger"] == "pcsms"
    assert entry["method"] == "GET"
    assert entry["path"] == "/api/v1/health"
    assert entry["status_code"] == 200
    assert isinstance(entry["duration_ms"], (int, float))
    assert "timestamp" in entry and "message" in entry

    # caplog must continue receiving records (root logger handlers were NOT cleared)
    assert any(
        rec.name == "pcsms" and getattr(rec, "request_id", None) == "trace-abc-123"
        for rec in caplog.records
    )


def test_cors_exposes_request_id_and_retry_after(client):
    res = client.get("/api/v1/health", headers={"Origin": "http://localhost:3000"})
    assert res.status_code == 200
    exposed = {
        h.strip()
        for h in res.headers.get("access-control-expose-headers", "").split(",")
        if h.strip()
    }
    assert {"X-Total-Count", "Content-Disposition", "X-Request-ID", "Retry-After"} <= exposed


def test_unhandled_exception_logs_traceback_with_request_id_and_returns_header(caplog, capsys):
    caplog.set_level(logging.INFO, logger="pcsms")
    boom_path = "/api/v1/_test_unhandled_boom"

    @app.get(boom_path)
    def _boom_route():
        raise RuntimeError("boom-test-error")

    try:
        err_client = TestClient(app, raise_server_exceptions=False)
        res = err_client.get(boom_path, headers={"X-Request-ID": "err-req-99"})
        assert res.status_code == 500
        assert res.json() == {"detail": "Internal server error"}
        assert res.headers["X-Request-ID"] == "err-req-99"

        parsed_logs = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
        error_logs = [
            entry
            for entry in parsed_logs
            if entry.get("request_id") == "err-req-99" and entry.get("level") == "ERROR"
        ]
        assert error_logs, parsed_logs
        assert "RuntimeError: boom-test-error" in error_logs[-1]["exc_info"]
        assert any(
            rec.levelno == logging.ERROR and getattr(rec, "request_id", None) == "err-req-99"
            for rec in caplog.records
        )
    finally:
        app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", None) != boom_path]


def test_configure_logging_is_idempotent_across_multiple_lifespans():
    with TestClient(app):
        pass
    with TestClient(app):
        pass
    json_handlers = [
        h for h in logging_config.app_logger.handlers if getattr(h, "_pcsms_json_handler", False)
    ]
    assert len(json_handlers) == 1
