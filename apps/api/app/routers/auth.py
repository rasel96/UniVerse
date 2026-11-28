from __future__ import annotations

from typing import Any

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.config import settings
from app.db import get_pool
from app.deps import (
    PROFILE_SELECT,
    check_rate_bucket,
    clear_rate_bucket,
    get_active_user,
    get_current_user,
    rate_limit,
    record_rate_hit,
    write_audit_log,
)
from app.schemas import (
    ChangePasswordRequest,
    LoginRequest,
    MessageOut,
    RegisterRequest,
    TokenOut,
    UserOut,
)
from app.security import (
    create_access_token,
    create_file_token,
    dummy_password_check,
    hash_password,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])

_COOKIE = "access_token"
_COOKIE_MAX_AGE = settings.jwt_expire_minutes * 60


def _cookie_samesite() -> str:
    if settings.cookie_samesite.strip().lower() in ("lax", "strict", "none"):
        return settings.cookie_samesite.strip().lower()
    return "lax" if settings.is_local else "none"


def _set_auth_cookie(response: Response, token: str) -> None:
    samesite = _cookie_samesite()
    secure = (not settings.is_local) or (samesite == "none")
    response.set_cookie(
        key=_COOKIE,
        value=token,
        max_age=_COOKIE_MAX_AGE,
        httponly=True,
        samesite=samesite,  # type: ignore[arg-type]
        secure=secure,
        path="/",
    )


def _token_response(token: str, user: dict[str, Any], response: Response) -> TokenOut:
    # Only attach a browser session cookie for ACTIVE accounts so PENDING users
    # are not left with a cookie that triggers 403 on every dashboard visit.
    if user.get("status") == "ACTIVE":
        _set_auth_cookie(response, token)
    return TokenOut(
        access_token=token,
        expires_in=_COOKIE_MAX_AGE,
        user=UserOut(**user),
    )


def _issue_token(user: dict[str, Any]) -> str:
    return create_access_token(
        str(user["id"]),
        {
            "role": user["role"],
            "tv": int(user.get("token_version") or 1),
        },
    )


@router.post(
    "/register",
    response_model=TokenOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("auth_register", max_requests=15, window_seconds=60))],
)
async def register(
    payload: RegisterRequest,
    response: Response,
    pool: asyncpg.Pool = Depends(get_pool),
) -> TokenOut:
    existing = await pool.fetchrow(
        "SELECT email, university_id FROM profiles WHERE email = $1 OR university_id = $2",
        payload.email,
        payload.university_id.strip(),
    )
    if existing is not None:
        if existing["email"] == payload.email:
            raise HTTPException(
                status_code=409, detail="An account with this email already exists"
            )
        raise HTTPException(
            status_code=409, detail="This university ID is already registered"
        )

    if payload.department_id is not None:
        dept_ok = await pool.fetchval(
            "SELECT 1 FROM departments WHERE id = $1", payload.department_id
        )
        if not dept_ok:
            raise HTTPException(status_code=422, detail="Unknown department")

    initial_status = "PENDING" if payload.role in ("TEACHER", "STAFF") else "ACTIVE"
    is_student = payload.role == "STUDENT"
    batch_session = (
        payload.batch_session.strip()
        if is_student and payload.batch_session and payload.batch_session.strip()
        else None
    )
    current_semester = payload.current_semester if is_student else None
    designation = (
        payload.designation.strip()
        if (not is_student) and payload.designation and payload.designation.strip()
        else None
    )

    try:
        password_hash = hash_password(payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        row = await pool.fetchrow(
            """
            INSERT INTO profiles (email, password_hash, full_name, university_id,
                                  role, status, department_id, batch_session,
                                  current_semester, designation, preferred_lang)
            VALUES ($1, $2, $3, $4, $5::user_role, $6::account_status, $7, $8, $9, $10, $11)
            RETURNING id
            """,
            payload.email,
            password_hash,
            payload.full_name.strip(),
            payload.university_id.strip(),
            payload.role,
            initial_status,
            payload.department_id,
            batch_session,
            current_semester,
            designation,
            payload.preferred_lang,
        )
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(status_code=409, detail="Account already exists") from exc

    profile = await pool.fetchrow(f"{PROFILE_SELECT} WHERE p.id = $1", row["id"])
    assert profile is not None
    user = dict(profile)

    token = _issue_token(user)
    return _token_response(token, user, response)


@router.post(
    "/login",
    response_model=TokenOut,
    dependencies=[Depends(rate_limit("auth_login", max_requests=25, window_seconds=60))],
)
async def login(
    payload: LoginRequest,
    response: Response,
    pool: asyncpg.Pool = Depends(get_pool),
) -> TokenOut:
    # Per-email failed-login throttle (P-004): blocks distributed brute force even across IPs.
    email_bucket = f"auth_login_fail:{payload.email}"
    check_rate_bucket(email_bucket, max_requests=10, window_seconds=900, record=False)

    credentials = await pool.fetchrow(
        "SELECT id, password_hash FROM profiles WHERE email = $1",
        payload.email,
    )
    if credentials is None:
        dummy_password_check(payload.password)
        record_rate_hit(email_bucket)
        raise HTTPException(status_code=401, detail="Incorrect email or password")

    if not verify_password(payload.password, credentials["password_hash"]):
        record_rate_hit(email_bucket)
        raise HTTPException(status_code=401, detail="Incorrect email or password")

    clear_rate_bucket(email_bucket)
    row = await pool.fetchrow(f"{PROFILE_SELECT} WHERE p.id = $1", credentials["id"])
    assert row is not None
    profile = dict(row)
    if profile["status"] == "SUSPENDED":
        raise HTTPException(status_code=403, detail="This account has been suspended")

    token = _issue_token(profile)
    return _token_response(token, profile, response)


@router.get("/me", response_model=UserOut)
async def me(user: dict[str, Any] = Depends(get_active_user)) -> UserOut:
    return UserOut(**user)


@router.post("/file-token")
async def issue_file_token(
    user: dict[str, Any] = Depends(get_active_user),
) -> dict[str, Any]:
    """Issue a short-lived (15 min) read-only token for direct cross-origin file/image URLs."""
    token = create_file_token(
        str(user["id"]), tv=int(user.get("token_version") or 1), minutes=15
    )
    return {"file_token": token, "expires_in": 900}


@router.post(
    "/change-password",
    response_model=TokenOut,
    dependencies=[Depends(rate_limit("auth_change_pw", max_requests=10, window_seconds=300))],
)
async def change_password(
    payload: ChangePasswordRequest,
    response: Response,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> TokenOut:
    """Verify current password, rotate hash, revoke all prior tokens, and issue a fresh token."""
    current_hash = await pool.fetchval(
        "SELECT password_hash FROM profiles WHERE id = $1", user["id"]
    )
    if not current_hash or not verify_password(payload.current_password, current_hash):
        raise HTTPException(status_code=401, detail="Current password is incorrect")
    if payload.new_password == payload.current_password:
        raise HTTPException(
            status_code=422, detail="New password must be different from your current password"
        )

    try:
        new_hash = hash_password(payload.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    await pool.execute(
        """
        UPDATE profiles
        SET password_hash = $2,
            token_version = token_version + 1
        WHERE id = $1
        """,
        user["id"],
        new_hash,
    )
    await write_audit_log(
        pool,
        actor=user,
        action="auth.change_password",
        entity_type="profile",
        entity_id=user["id"],
    )

    refreshed = await pool.fetchrow(f"{PROFILE_SELECT} WHERE p.id = $1", user["id"])
    assert refreshed is not None
    profile = dict(refreshed)
    token = _issue_token(profile)
    return _token_response(token, profile, response)


@router.post("/logout", response_model=MessageOut)
async def logout(response: Response) -> MessageOut:
    samesite = _cookie_samesite()
    secure = (not settings.is_local) or (samesite == "none")
    response.delete_cookie(_COOKIE, path="/", samesite=samesite, secure=secure)  # type: ignore[arg-type]
    return MessageOut(message="Signed out")


@router.post("/logout-all", response_model=MessageOut)
async def logout_all(
    response: Response,
    user: dict[str, Any] = Depends(get_current_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    """Revoke every active JWT for this account across all devices (P-043)."""
    await pool.execute(
        "UPDATE profiles SET token_version = token_version + 1 WHERE id = $1",
        user["id"],
    )
    await write_audit_log(
        pool,
        actor=user,
        action="auth.logout_all",
        entity_type="profile",
        entity_id=user["id"],
    )
    response.delete_cookie(_COOKIE, path="/")
    return MessageOut(message="Signed out of all sessions")
