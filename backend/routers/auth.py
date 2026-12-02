from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

import audit
import auth
import database
import models
import rate_limit
import schemas
from config import settings

router = APIRouter(prefix="/auth", tags=["auth"])


def _record_failed_login(
    db: Session,
    client_ip: str,
    email: str,
    backend_name: str,
    reason: object,
    user: models.User | None = None,
) -> None:
    failed_user = user if user is not None else db.query(models.User).filter(models.User.email == email).first()
    rate_limit.record_login_attempt(db, client_ip, email, success=False)
    audit.record(
        db,
        failed_user,
        "login_failed",
        "users",
        failed_user.id if failed_user is not None else None,
        after={
            "email": email,
            "auth_backend": backend_name,
            "client_ip": client_ip,
            "reason": str(reason),
        },
    )
    db.commit()


@router.post("/login", response_model=schemas.LoginResponse)
def login(body: schemas.LoginRequest, request: Request, db: Session = Depends(database.get_db)):
    """Exchange email + password for a bearer access token.

    Cognito is the default; ``AUTH_BACKEND=local`` checks a local password hash
    and issues an HS256 token instead.
    """
    email = body.email.lower()
    client_ip = rate_limit.extract_client_ip(request)
    rate_limit.check_login_rate_limit(db, client_ip, email)

    if settings.AUTH_BACKEND == "local":
        try:
            user = auth.local_sign_in(db, email, body.password)
        except HTTPException as exc:
            if exc.status_code in (401, 403):
                _record_failed_login(db, client_ip, email, "local", exc.detail)
            raise
        token, expires_in = auth.local_token(user)
        user.last_login_at = auth.utcnow()
        rate_limit.record_login_attempt(db, client_ip, email, success=True)
        audit.record(
            db,
            user,
            "login",
            "users",
            user.id,
            after={
                "email": user.email,
                "role": user.role,
                "auth_backend": "local",
                "client_ip": client_ip,
            },
        )
        db.commit()
        return schemas.LoginResponse(
            access_token=token, expires_in=expires_in, role=user.role,
        )

    disabled_user = None
    try:
        result = auth.sign_in(email, body.password)
        identity = auth.decode_token(result["IdToken"], "id")
        access = auth.decode_token(result["AccessToken"], "access")
        if identity["sub"] != access["sub"]:
            raise HTTPException(status_code=401, detail="Invalid or expired token")
        role = auth.role_from_groups(access.get("cognito:groups"))
        now = auth.utcnow()

        user = db.query(models.User).filter(models.User.cognito_sub == identity["sub"]).first()
        if user is None:
            user = models.User(cognito_sub=identity["sub"], created_at=now)
            db.add(user)
        elif not user.is_active:
            disabled_user = user
            raise HTTPException(status_code=403, detail="Account is disabled")
    except HTTPException as exc:
        if exc.status_code in (401, 403):
            _record_failed_login(
                db, client_ip, email, settings.AUTH_BACKEND, exc.detail, user=disabled_user
            )
        raise

    user.email = identity.get("email", email).lower()
    user.role = role
    user.last_login_at = now
    db.flush()
    rate_limit.record_login_attempt(db, client_ip, email, success=True)
    audit.record(
        db,
        user,
        "login",
        "users",
        user.id,
        after={
            "email": user.email,
            "role": role,
            "auth_backend": settings.AUTH_BACKEND,
            "client_ip": client_ip,
        },
    )
    db.commit()
    return schemas.LoginResponse(
        access_token=result["AccessToken"],
        expires_in=result.get("ExpiresIn", 3600),
        role=role,
    )


@router.get("/me", response_model=schemas.CurrentUserResponse)
def me(user: models.User = Depends(auth.get_current_user)):
    return user


@router.post("/change-password", status_code=204)
def change_password(
    body: schemas.ChangePasswordRequest,
    credentials: HTTPAuthorizationCredentials = Depends(auth._bearer_scheme),
    user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """Change the signed-in user's own password (checked by Cognito or locally). Passwords are never stored or logged."""
    if body.new_password == body.current_password:
        raise HTTPException(status_code=422, detail="New password must differ from the current password")
    if settings.AUTH_BACKEND == "local":
        auth.local_change_password(db, user, body.current_password, body.new_password)
        audit.record(db, user, "change_password", "users", user.id)
        db.commit()
        return Response(status_code=204)
    auth.change_password(credentials.credentials, body.current_password, body.new_password)
    audit.record(db, user, "change_password", "users", user.id)
    db.commit()
    return Response(status_code=204)


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    claims: dict = Depends(auth.get_token_claims),
    user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """Revoke the caller's access token for the rest of its lifetime."""
    now = auth.utcnow()
    db.query(models.RevokedToken).filter(models.RevokedToken.expires_at < now).delete()
    db.add(models.RevokedToken(
        jti=claims["jti"],
        expires_at=datetime.fromtimestamp(claims["exp"], tz=timezone.utc),
    ))
    audit.record(
        db,
        user,
        "logout",
        "users",
        user.id,
        after={
            "email": user.email,
            "client_ip": rate_limit.extract_client_ip(request),
        },
    )
    db.commit()
    return Response(status_code=204)
