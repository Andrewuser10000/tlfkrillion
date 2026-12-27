"""Handle registration, login, refresh, logout, and current-user auth endpoints.

Edit this file when auth endpoint behavior, cookies, or refresh-session rules change.
Copy the route and helper pattern here when you add another small auth endpoint group.
"""

from __future__ import annotations

import hmac
from datetime import UTC, datetime, timedelta
from typing import Any

import aiosqlite
from aiohttp import web

from backend.app_keys import DB, SETTINGS
from backend.auth.access import require_user
from backend.auth.accounts import create_player
from backend.auth.passwords import hash_password, verify_password
from backend.auth.tokens import build_access_token, create_refresh_token_pair, hash_refresh_token
from backend.config import Settings
from backend.db.refresh_sessions import create_session, delete_expired_sessions, delete_session, get_session, rotate_session
from backend.db.users import get_user_by_id, get_user_by_username, row_to_user, set_user_password_and_admin
from backend.http.json_api import AppError, ok, read_json
from backend.http.middleware import require_allowed_origin


def _set_auth_cookies(response: web.StreamResponse, settings: Settings, user: dict[str, Any], refresh_cookie_value: str) -> None:
    access_token = build_access_token(settings, user)
    response.set_cookie(
        settings.access_cookie_name,
        access_token,
        max_age=settings.access_ttl_seconds,
        httponly=True,
        samesite="Lax",
        secure=settings.secure_cookies,
        path="/",
    )
    response.set_cookie(
        settings.refresh_cookie_name,
        refresh_cookie_value,
        max_age=settings.refresh_ttl_seconds,
        httponly=True,
        samesite="Lax",
        secure=settings.secure_cookies,
        path="/api/auth",
    )


def clear_auth_cookies(response: web.StreamResponse, settings: Settings) -> None:
    response.del_cookie(settings.access_cookie_name, path="/")
    response.del_cookie(settings.refresh_cookie_name, path="/api/auth")


def _parse_refresh_cookie(raw_value: str | None) -> tuple[str, str] | None:
    if not raw_value or "." not in raw_value:
        return None
    session_id, raw_token = raw_value.split(".", 1)
    if not session_id or not raw_token:
        return None
    return session_id, raw_token


async def login(request: web.Request) -> web.Response:
    require_allowed_origin(request)
    payload = await read_json(request)
    username = str(payload.get("username", "")).strip()
    password = str(payload.get("password", ""))
    if not username or not password:
        raise AppError(400, "bad_request", "Username and password are required.")

    db = request.app[DB]
    user_row = await get_user_by_username(db, username)
    if user_row is None or not verify_password(user_row["password_hash"], password):
        raise AppError(401, "invalid_credentials", "Wrong username or password.")
    return await _sign_in(request, user_row)


async def register(request: web.Request) -> web.Response:
    require_allowed_origin(request)
    payload = await read_json(request)
    username = payload.get("username")
    password = payload.get("password")
    if isinstance(password, str) and len(password) > 128:
        raise AppError(400, "bad_request", "Password must be at most 128 characters.")
    if isinstance(username, str):
        username = username.strip()
    user_row = await create_player(request.app[DB], username, password)
    return await _sign_in(request, user_row, status=201)


async def _sign_in(request: web.Request, user_row: aiosqlite.Row, *, status: int = 200) -> web.Response:
    db = request.app[DB]
    settings = request.app[SETTINGS]
    old_cookie = _parse_refresh_cookie(request.cookies.get(settings.refresh_cookie_name))
    if old_cookie is not None:
        await delete_session(db, old_cookie[0])
    # Old sessions that nobody refreshed would stay forever, so remove them on each login.
    await delete_expired_sessions(db)

    session_id, raw_token = create_refresh_token_pair()
    expires_at = (datetime.now(tz=UTC) + timedelta(seconds=settings.refresh_ttl_seconds)).isoformat(timespec="seconds")
    await create_session(db, session_id, user_row["id"], hash_refresh_token(settings, raw_token), expires_at)

    user = row_to_user(user_row)
    response = ok({"user": user}, status=status)
    _set_auth_cookies(response, settings, user, f"{session_id}.{raw_token}")
    return response


async def refresh(request: web.Request) -> web.Response:
    require_allowed_origin(request)
    settings = request.app[SETTINGS]
    parsed_cookie = _parse_refresh_cookie(request.cookies.get(settings.refresh_cookie_name))
    if parsed_cookie is None:
        raise AppError(401, "not_authenticated", "Refresh session is missing.")

    session_id, raw_token = parsed_cookie
    db = request.app[DB]
    session = await get_session(db, session_id)
    if session is None:
        raise AppError(401, "not_authenticated", "Refresh session is invalid.")
    if not hmac.compare_digest(session["token_hash"], hash_refresh_token(settings, raw_token)):
        await delete_session(db, session_id)
        raise AppError(401, "not_authenticated", "Refresh session is invalid.")

    if datetime.fromisoformat(session["expires_at"]) <= datetime.now(tz=UTC):
        await delete_session(db, session_id)
        raise AppError(401, "not_authenticated", "Refresh session expired.")

    user_row = await get_user_by_id(db, session["user_id"])
    if user_row is None:
        await delete_session(db, session_id)
        raise AppError(401, "not_authenticated", "User does not exist.")

    _, new_raw_token = create_refresh_token_pair()
    expires_at = (datetime.now(tz=UTC) + timedelta(seconds=settings.refresh_ttl_seconds)).isoformat(timespec="seconds")
    await rotate_session(db, session_id, hash_refresh_token(settings, new_raw_token), expires_at)

    user = row_to_user(user_row)
    response = ok({"user": user})
    _set_auth_cookies(response, settings, user, f"{session_id}.{new_raw_token}")
    return response


async def logout(request: web.Request) -> web.Response:
    require_allowed_origin(request)
    settings = request.app[SETTINGS]
    parsed_cookie = _parse_refresh_cookie(request.cookies.get(settings.refresh_cookie_name))
    if parsed_cookie is not None:
        await delete_session(request.app[DB], parsed_cookie[0])
    response = ok({"logged_out": True})
    clear_auth_cookies(response, settings)
    return response


async def me(request: web.Request) -> web.Response:
    user = require_user(request)
    db = request.app[DB]
    user_row = await get_user_by_id(db, user["id"])
    if user_row is None:
        raise AppError(401, "not_authenticated", "User does not exist.")
    return ok({"user": row_to_user(user_row)})


async def change_password(request: web.Request) -> web.Response:
    require_allowed_origin(request)
    user = require_user(request)
    db = request.app[DB]
    user_row = await get_user_by_id(db, user["id"])
    if user_row is None:
        raise AppError(401, "not_authenticated", "User does not exist.")
    if user_row["username"].casefold() == "user":
        raise AppError(403, "account_not_eligible", "The shared user account cannot change its password here.")

    payload = await read_json(request)
    current_password = payload.get("current_password")
    new_password = payload.get("new_password")
    if not isinstance(current_password, str) or not isinstance(new_password, str):
        raise AppError(400, "bad_request", "Enter your current password and a new password.")
    if not verify_password(user_row["password_hash"], current_password):
        raise AppError(401, "invalid_credentials", "Your current password is incorrect.")
    if len(new_password) < 8 or len(new_password) > 128:
        raise AppError(400, "bad_request", "Your new password must be between 8 and 128 characters.")

    await set_user_password_and_admin(db, user_row["id"], hash_password(new_password), bool(user_row["is_admin"]))
    return ok({"password_changed": True})


def setup_auth_routes(app: web.Application) -> None:
    app.router.add_post("/api/auth/register", register)
    app.router.add_post("/api/auth/login", login)
    app.router.add_post("/api/auth/refresh", refresh)
    app.router.add_post("/api/auth/logout", logout)
    app.router.add_post("/api/auth/me", me)
    app.router.add_post("/api/auth/change-password", change_password)
