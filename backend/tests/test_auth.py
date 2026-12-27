"""Test backend auth flows, roles, cookies, and auth-related CORS behavior.

Edit this file when login, refresh, logout, or admin-access behavior changes.
Copy a test pattern here when you add another auth rule or auth endpoint.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from backend.app_keys import DB, SETTINGS
from backend.auth.passwords import hash_password, verify_password
from backend.auth.tokens import build_access_token
from backend.config import DEFAULT_COOKIE_SECRET, Settings
from backend.db.refresh_sessions import count_sessions
from backend.db.seed import seed_startup_data
from backend.db.users import list_users
from backend.main import create_app, on_cleanup, on_startup
from backend.tests.conftest import login


def test_password_hashing() -> None:
    password_hash = hash_password("secret")
    assert password_hash != "secret"
    assert verify_password(password_hash, "secret") is True
    assert verify_password(password_hash, "wrong") is False


@pytest.mark.asyncio
async def test_login_success_and_me(client, create_user, auth_headers) -> None:
    await create_user("user", "user")
    response = await client.post("/api/auth/login", json={"username": "user", "password": "user"}, headers=auth_headers)
    assert response.status == 200
    payload = await response.json()
    assert payload["ok"] is True
    assert payload["data"]["user"]["username"] == "user"

    me_response = await client.post("/api/auth/me", json={})
    assert me_response.status == 200


@pytest.mark.asyncio
async def test_register_creates_signed_in_player_and_rejects_duplicate(client, auth_headers) -> None:
    credentials = {"username": "reef-diver", "password": "new-password", "is_admin": True}
    response = await client.post("/api/auth/register", json=credentials, headers=auth_headers)
    assert response.status == 201
    user = (await response.json())["data"]["user"]
    assert user["username"] == "reef-diver"
    assert user["is_admin"] is False
    assert "password_hash" not in user
    assert (await client.post("/api/auth/me", json={})).status == 200
    assert (await client.post("/api/auth/refresh", json={}, headers=auth_headers)).status == 200

    duplicate = await client.post("/api/auth/register", json={**credentials, "password": "other-password"}, headers=auth_headers)
    assert duplicate.status == 409
    assert (await duplicate.json())["error"]["code"] == "already_exists"
    await login(client, "reef-diver", "new-password", auth_headers)


@pytest.mark.asyncio
@pytest.mark.parametrize("username,password", [("x", "new-password"), ("good-name", "short"), ("good-name", "a" * 129), (12345, "new-password")])
async def test_register_rejects_invalid_credentials(client, auth_headers, username, password) -> None:
    response = await client.post("/api/auth/register", json={"username": username, "password": password}, headers=auth_headers)
    assert response.status == 400


@pytest.mark.asyncio
async def test_register_rejects_foreign_origin(client) -> None:
    response = await client.post(
        "/api/auth/register",
        json={"username": "reef-diver", "password": "new-password"},
        headers={"Origin": "https://other.example"},
    )
    assert response.status == 403


@pytest.mark.asyncio
async def test_login_invalid_credentials(client, create_user, auth_headers) -> None:
    await create_user("user", "user")
    response = await client.post("/api/auth/login", json={"username": "user", "password": "wrong"}, headers=auth_headers)
    assert response.status == 401


@pytest.mark.asyncio
async def test_requires_auth(client) -> None:
    response = await client.post("/api/admin/users/list", json={})
    assert response.status == 401


@pytest.mark.asyncio
async def test_tampered_access_cookie_returns_401(client, create_user, auth_headers, extract_cookie) -> None:
    await create_user("user", "user")
    await login(client, "user", "user", auth_headers)
    access_cookie = extract_cookie(client, "template_access", "/")

    response = await client.post("/api/auth/me", json={}, cookies={"template_access": f"{access_cookie}tampered"})
    assert response.status == 401


@pytest.mark.asyncio
async def test_expired_access_cookie_returns_401(client, create_user) -> None:
    await create_user("user", "user")
    expired_settings = Settings(
        mode="test",
        host="127.0.0.1",
        port=8081,
        db_path=client.app[SETTINGS].db_path,
        cookie_secret=client.app[SETTINGS].cookie_secret,
        frontend_origin=client.app[SETTINGS].frontend_origin,
        access_ttl_seconds=-1,
    )
    expired_token = build_access_token(
        expired_settings,
        {
            "id": 1,
            "username": "user",
            "is_admin": False,
        },
    )

    response = await client.post("/api/auth/me", json={}, cookies={"template_access": expired_token})
    assert response.status == 401


@pytest.mark.asyncio
async def test_auth_error_keeps_cors_headers_for_localhost_origin(client) -> None:
    response = await client.post("/api/auth/me", json={}, headers={"Origin": "http://localhost:5101"})
    assert response.status == 401
    assert response.headers["Access-Control-Allow-Origin"] == "http://localhost:5101"
    assert response.headers["Access-Control-Allow-Credentials"] == "true"


@pytest.mark.asyncio
async def test_admin_forbidden_for_normal_user(client, create_user, auth_headers) -> None:
    await create_user("user", "user")
    await login(client, "user", "user", auth_headers)
    response = await client.post("/api/admin/users/list", json={})
    assert response.status == 403


@pytest.mark.asyncio
async def test_non_json_write_request_returns_400(client, create_user, auth_headers) -> None:
    await create_user("admin", "admin", True)
    await login(client, "admin", "admin", auth_headers)

    response = await client.post(
        "/api/game/questions/save",
        data="text=bad",
        headers={"Origin": "http://127.0.0.1:5101", "Content-Type": "application/x-www-form-urlencoded"},
    )
    assert response.status == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [b'{"username":', b"\xff", b"[]", b"null"])
async def test_invalid_json_returns_400_with_json_envelope(client, auth_headers, body) -> None:
    response = await client.post("/api/auth/login", data=body, headers={**auth_headers, "Content-Type": "application/json"})
    assert response.status == 400
    payload = await response.json()
    assert payload["ok"] is False
    assert payload["error"]["code"] == "bad_request"


@pytest.mark.asyncio
async def test_refresh_rotates_token(client, create_user, auth_headers, extract_cookie) -> None:
    await create_user("user", "user")
    await login(client, "user", "user", auth_headers)
    first_refresh = extract_cookie(client, "template_refresh")

    refresh_response = await client.post("/api/auth/refresh", json={}, headers=auth_headers)
    assert refresh_response.status == 200
    second_refresh = extract_cookie(client, "template_refresh")
    assert second_refresh != first_refresh

    invalid_response = await client.post(
        "/api/auth/refresh",
        json={},
        headers=auth_headers,
        cookies={"template_refresh": first_refresh},
    )
    assert invalid_response.status == 401


@pytest.mark.asyncio
async def test_refresh_reuse_revokes_session(client, create_user, auth_headers, extract_cookie, db) -> None:
    await create_user("user", "user")
    await login(client, "user", "user", auth_headers)
    first_refresh = extract_cookie(client, "template_refresh")

    refresh_response = await client.post("/api/auth/refresh", json={}, headers=auth_headers)
    assert refresh_response.status == 200
    assert await count_sessions(db) == 1

    invalid_response = await client.post(
        "/api/auth/refresh",
        json={},
        headers=auth_headers,
        cookies={"template_refresh": first_refresh},
    )
    assert invalid_response.status == 401
    assert await count_sessions(db) == 0


@pytest.mark.asyncio
async def test_expired_refresh_session_returns_401_and_deletes_session(client, create_user, auth_headers, db) -> None:
    await create_user("user", "user")
    await login(client, "user", "user", auth_headers)
    assert await count_sessions(db) == 1

    expired_at = (datetime.now(tz=UTC) - timedelta(minutes=1)).isoformat(timespec="seconds")
    await db.execute("UPDATE refresh_sessions SET expires_at = ? WHERE id IS NOT NULL", (expired_at,))
    await db.commit()

    response = await client.post("/api/auth/refresh", json={}, headers=auth_headers)
    assert response.status == 401
    assert await count_sessions(db) == 0


@pytest.mark.asyncio
async def test_logout_removes_refresh_session(client, create_user, auth_headers, db) -> None:
    await create_user("user", "user")
    await login(client, "user", "user", auth_headers)
    assert await count_sessions(db) == 1

    response = await client.post("/api/auth/logout", json={}, headers=auth_headers)
    assert response.status == 200
    assert await count_sessions(db) == 0


@pytest.mark.asyncio
async def test_dev_seed_only_creates_missing_users(tmp_path, monkeypatch) -> None:
    settings = Settings(
        mode="dev",
        host="127.0.0.1",
        port=8081,
        db_path=tmp_path / "seed.sqlite3",
        cookie_secret="test-secret",
        frontend_origin="http://127.0.0.1:5101",
    )
    app = create_app(settings)
    calls: list[str] = []

    def fake_hash_password(password: str) -> str:
        calls.append(password)
        return f"hashed:{password}"

    monkeypatch.setattr("backend.db.seed.hash_password", fake_hash_password)

    try:
        await on_startup(app)
        assert calls == ["admin", "user"]
        await seed_startup_data(app[DB], settings)
        users = await list_users(app[DB])
        assert [user["username"] for user in users] == ["admin", "user"]
        assert calls == ["admin", "user"]
    finally:
        await on_cleanup(app)


def test_create_app_refuses_default_secret_in_prod(tmp_path) -> None:
    settings = Settings(
        mode="prod",
        host="127.0.0.1",
        port=8081,
        db_path=tmp_path / "prod.sqlite3",
        cookie_secret=DEFAULT_COOKIE_SECRET,
        frontend_origin="http://127.0.0.1:5101",
    )

    with pytest.raises(ValueError, match="default COOKIE_SECRET"):
        create_app(settings)


@pytest.mark.asyncio
async def test_login_removes_expired_refresh_sessions(client, create_user, auth_headers, db) -> None:
    await create_user("user", "user")
    await login(client, "user", "user", auth_headers)
    expired_at = (datetime.now(tz=UTC) - timedelta(minutes=1)).isoformat(timespec="seconds")
    await db.execute("UPDATE refresh_sessions SET expires_at = ?", (expired_at,))
    await db.commit()
    client.session.cookie_jar.clear()

    await login(client, "user", "user", auth_headers)
    assert await count_sessions(db) == 1

@pytest.mark.asyncio
async def test_player_can_change_own_password(client, create_user, auth_headers) -> None:
    await create_user("reef-diver", "old-password")
    await login(client, "reef-diver", "old-password", auth_headers)
    response = await client.post("/api/auth/change-password", json={"current_password": "old-password", "new_password": "new-password"}, headers=auth_headers)
    assert response.status == 200
    await login(client, "reef-diver", "new-password", auth_headers)


@pytest.mark.asyncio
async def test_shared_user_cannot_change_password(client, create_user, auth_headers) -> None:
    await create_user("user", "user")
    await login(client, "user", "user", auth_headers)
    response = await client.post("/api/auth/change-password", json={"current_password": "user", "new_password": "new-password"}, headers=auth_headers)
    assert response.status == 403


@pytest.mark.asyncio
async def test_change_password_requires_correct_current_password(client, create_user, auth_headers) -> None:
    await create_user("reef-diver", "old-password")
    await login(client, "reef-diver", "old-password", auth_headers)
    response = await client.post("/api/auth/change-password", json={"current_password": "wrong-password", "new_password": "new-password"}, headers=auth_headers)
    assert response.status == 401
    await login(client, "reef-diver", "old-password", auth_headers)
