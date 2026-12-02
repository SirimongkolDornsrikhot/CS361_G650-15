"""Database-backed proxy-aware rate limiting for authentication endpoints."""

from datetime import datetime, timedelta, timezone
import math
import re
from typing import Optional

from fastapi import HTTPException, Request
from sqlalchemy import inspect
from sqlalchemy.orm import Session

import models
from config import settings

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def extract_client_ip(request: Request) -> str:
    """Extract client IP from leftmost X-Forwarded-For, falling back to request.client.host."""
    raw = ""
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        for part in forwarded_for.split(","):
            candidate = _CONTROL_CHARS_RE.sub("", part).strip()
            if candidate:
                raw = candidate
                break

    if not raw and request.client and request.client.host:
        raw = _CONTROL_CHARS_RE.sub("", request.client.host).strip()

    cleaned = raw[:64]
    return cleaned or "unknown"


def _retry_after_seconds(oldest: datetime, current_time: datetime, window: int) -> int:
    elapsed = (current_time - _as_utc(oldest)).total_seconds()
    return max(1, math.ceil(window - elapsed))


def check_login_rate_limit(
    db: Session,
    client_ip: str,
    email: str,
    now: Optional[datetime] = None,
) -> None:
    """Enforce per-(IP, email) failed-attempt and per-IP burst login limits."""
    current_time = _as_utc(now or datetime.now(timezone.utc))
    window = max(1, int(settings.AUTH_LOGIN_WINDOW_SECONDS))
    window_start = current_time - timedelta(seconds=window)

    normalized_ip = (client_ip or "unknown")[:64]
    normalized_email = (email or "").strip().lower()[:254]

    db.query(models.LoginAttempt).filter(
        models.LoginAttempt.created_at < window_start
    ).delete(synchronize_session=False)

    fail_limit = int(settings.AUTH_LOGIN_FAIL_LIMIT)
    if fail_limit > 0:
        failed_timestamps = (
            db.query(models.LoginAttempt.created_at)
            .filter(
                models.LoginAttempt.client_ip == normalized_ip,
                models.LoginAttempt.email == normalized_email,
                models.LoginAttempt.success.is_(False),
                models.LoginAttempt.created_at >= window_start,
            )
            .order_by(models.LoginAttempt.created_at.asc())
            .all()
        )
        if len(failed_timestamps) >= fail_limit:
            oldest = failed_timestamps[-fail_limit][0]
            retry_after = _retry_after_seconds(oldest, current_time, window)
            raise HTTPException(
                status_code=429,
                detail="Too many login attempts. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )

    rate_limit = int(settings.AUTH_LOGIN_RATE_LIMIT)
    if rate_limit > 0:
        all_timestamps = (
            db.query(models.LoginAttempt.created_at)
            .filter(
                models.LoginAttempt.client_ip == normalized_ip,
                models.LoginAttempt.created_at >= window_start,
            )
            .order_by(models.LoginAttempt.created_at.asc())
            .all()
        )
        if len(all_timestamps) >= rate_limit:
            oldest = all_timestamps[-rate_limit][0]
            retry_after = _retry_after_seconds(oldest, current_time, window)
            raise HTTPException(
                status_code=429,
                detail="Too many login attempts. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )


def record_login_attempt(
    db: Session,
    client_ip: str,
    email: str,
    success: bool,
    now: Optional[datetime] = None,
) -> models.LoginAttempt:
    """Stage a LoginAttempt row in the current session (caller commits)."""
    attempt = models.LoginAttempt(
        client_ip=(client_ip or "unknown")[:64],
        email=(email or "").strip().lower()[:254],
        success=bool(success),
        created_at=_as_utc(now or datetime.now(timezone.utc)),
    )
    db.add(attempt)
    return attempt


def reset_login_rate_limits(db: Session) -> int:
    """Clear all LoginAttempt rows (intended for test isolation)."""
    if not inspect(db.get_bind()).has_table(models.LoginAttempt.__tablename__):
        return 0
    deleted = db.query(models.LoginAttempt).delete(synchronize_session=False)
    db.commit()
    return int(deleted or 0)
