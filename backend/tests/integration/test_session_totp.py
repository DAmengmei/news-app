"""M2-01 会话、CSRF、限流、管理员 TOTP 与一次性恢复码集成测试。"""

from __future__ import annotations

import hashlib
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

import httpx
import pyotp
import pytest
from sqlalchemy import delete, func, select

from app.cli.bootstrap_admin import BootstrapError, create_first_admin
from app.config import get_settings
from app.db.models.user import User, UserSession
from app.main import create_app
from app.security.passwords import hash_password
from app.security.rate_limit import RateLimiter

UTC = timezone.utc
MEMBER_PASSWORD = "Meridian-Member-Test-2026!"
ADMIN_PASSWORD = "Meridian-Admin-Setup-2026!"


def _settings(isolated_test_database_url: str):
    return get_settings().model_copy(
        update={
            "app_env": "test",
            "database_url": isolated_test_database_url,
            "db_probe_timeout_seconds": 2.0,
            "session_secret": "m201-session-secret-for-tests-32-bytes-min",
            "totp_encryption_key": "m201-totp-encryption-key-for-tests",
            "login_rate_limit_attempts": 5,
            "login_rate_limit_window_seconds": 900,
            "login_ip_rate_limit_attempts": 20,
        }
    )


@asynccontextmanager
async def _api(isolated_test_database_url: str):
    settings = _settings(isolated_test_database_url)
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="https://testserver"
        ) as client:
            try:
                yield app, client, settings
            finally:
                async with app.state.db.session_factory() as session:
                    async with session.begin():
                        await session.execute(
                            delete(User).where(User.email.like("m201_%@%"))
                        )


async def _create_user(
    app,
    *,
    tag: str,
    role: str = "member",
    status: str = "active",
    password: str = MEMBER_PASSWORD,
) -> int:
    session_factory = app.state.db.session_factory
    email = f"m201_{tag}_{uuid4().hex[:8]}@example.test"
    async with session_factory() as session:
        async with session.begin():
            user = User(
                email=email,
                email_verified_at=datetime.now(UTC),
                password_hash=hash_password(password),
                role=role,
                status=status,
                onboarding_completed=True,
            )
            session.add(user)
            await session.flush()
            user_id = int(user.id)
    # stash email on the id? return separately via helper below
    async with session_factory() as session:
        row = await session.get(User, user_id)
        assert row is not None
    return user_id


async def _user_row(app, user_id: int) -> User:
    async with app.state.db.session_factory() as session:
        row = await session.get(User, user_id)
        assert row is not None
        return row


async def _anon_csrf(client) -> str:
    response = await client.get("/api/v1/auth/csrf")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["data"]["mode"] == "anonymous"
    return payload["data"]["csrf_token"]


async def _login(
    client,
    *,
    email: str,
    password: str,
    csrf: str,
    keep_logged_in: bool = True,
):
    return await client.post(
        "/api/v1/auth/login",
        json={
            "email": email,
            "password": password,
            "keep_logged_in": keep_logged_in,
            "device_name": "pytest-device",
            "device_type": "desktop_web",
        },
        headers={"X-CSRF-Token": csrf},
    )


def _set_cookies(response) -> list[str]:
    return response.headers.get_list("set-cookie")


def _session_cookie_header(response) -> str:
    return next(
        value for value in _set_cookies(response) if value.startswith("jw_sid=")
    )


async def _session_count(app, user_id: int, *, active_only: bool = False) -> int:
    async with app.state.db.session_factory() as session:
        stmt = select(func.count()).select_from(UserSession).where(
            UserSession.user_id == user_id
        )
        if active_only:
            stmt = stmt.where(UserSession.revoked_at.is_(None))
        return int(await session.scalar(stmt) or 0)


@pytest.mark.asyncio
async def test_member_login_cookie_csrf_me_and_logout(isolated_test_database_url) -> None:
    async with _api(isolated_test_database_url) as (app, client, _settings_value):
        user_id = await _create_user(app, tag="member")
        user = await _user_row(app, user_id)
        email = user.email
        csrf = await _anon_csrf(client)
        response = await _login(
            client, email=email, password=MEMBER_PASSWORD, csrf=csrf, keep_logged_in=True
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["ok"] is True
        data = payload["data"]
        assert data["status"] == "authenticated"
        assert data["user"]["role"] == "member"
        assert data["user"]["totp_enabled"] is False
        session_csrf = data["csrf_token"]
        assert session_csrf != csrf  # 登录后从匿名令牌轮换为会话绑定令牌
        cookie_text = _session_cookie_header(response)
        assert "HttpOnly" in cookie_text
        assert "Secure" in cookie_text
        assert "SameSite=Lax" in cookie_text
        assert "Path=/" in cookie_text
        assert "Max-Age=2592000" in cookie_text
        raw_session_token = client.cookies.get("jw_sid")
        assert raw_session_token and raw_session_token != ""

        async with app.state.db.session_factory() as session:
            session_row = (
                await session.execute(
                    select(UserSession).where(UserSession.user_id == user_id)
                )
            ).scalar_one()
            assert session_row.session_token_hash == hashlib.sha256(
                raw_session_token.encode()
            ).hexdigest()
            assert session_row.csrf_token_hash == hashlib.sha256(
                session_csrf.encode()
            ).hexdigest()
            assert session_row.session_token_hash != raw_session_token
            assert session_row.keep_logged_in is True
            delta = session_row.expires_at - datetime.now(UTC)
            assert delta.days <= 30 and delta.days >= 29

        me = await client.get("/api/v1/me")
        assert me.status_code == 200
        me_data = me.json()["data"]
        assert me_data["email"] == email
        assert me_data["role"] == "member"
        assert me_data["totp_enabled"] is False
        assert "password_hash" not in me_data
        assert "totp_secret_enc" not in me_data
        assert "recovery_codes_hash" not in me_data

        admin = await client.get("/api/v1/admin/overview")
        assert admin.status_code == 403
        assert admin.json()["error"]["code"] == "ADMIN_REQUIRED"

        missing = await client.post("/api/v1/auth/logout")
        assert missing.status_code == 403
        assert missing.json()["error"]["code"] == "CSRF_MISSING"
        wrong = await client.post(
            "/api/v1/auth/logout", headers={"X-CSRF-Token": "wrong"}
        )
        assert wrong.status_code == 403
        assert wrong.json()["error"]["code"] == "CSRF_INVALID"
        rotated_response = await client.get("/api/v1/auth/csrf")
        assert rotated_response.status_code == 200
        rotated_data = rotated_response.json()["data"]
        assert rotated_data["mode"] == "session"
        rotated_csrf = rotated_data["csrf_token"]
        assert rotated_csrf != session_csrf
        old_token = await client.post(
            "/api/v1/auth/logout", headers={"X-CSRF-Token": session_csrf}
        )
        assert old_token.status_code == 403
        assert old_token.json()["error"]["code"] == "CSRF_INVALID"
        assert (await client.get("/api/v1/me")).status_code == 200
        logout = await client.post(
            "/api/v1/auth/logout", headers={"X-CSRF-Token": rotated_csrf}
        )
        assert logout.status_code == 200
        assert logout.json()["data"] == {"logged_out": True}
        assert await _session_count(app, user_id, active_only=True) == 0
        after = await client.get("/api/v1/me")
        assert after.status_code == 401
        assert after.json()["error"]["code"] == "AUTH_REQUIRED"

        # 不勾选保持登录：Cookie 为会话级（无 Max-Age），服务器仍设较短有效期。
        anon = await _anon_csrf(client)
        session_login = await _login(
            client, email=email, password=MEMBER_PASSWORD, csrf=anon, keep_logged_in=False
        )
        assert session_login.status_code == 200
        session_cookie = _session_cookie_header(session_login)
        assert "Max-Age" not in session_cookie
        async with app.state.db.session_factory() as session:
            row = (
                await session.execute(
                    select(UserSession)
                    .where(UserSession.user_id == user_id, UserSession.keep_logged_in.is_(False))
                    .order_by(UserSession.id.desc())
                    .limit(1)
                )
            ).scalar_one()
            delta = row.expires_at - datetime.now(UTC)
            assert delta.total_seconds() < 13 * 3600


@pytest.mark.asyncio
async def test_csrf_required_and_mismatch_for_public_and_session_writes(
    isolated_test_database_url,
) -> None:
    async with _api(isolated_test_database_url) as (app, client, _settings_value):
        user_id = await _create_user(app, tag="csrf")
        user = await _user_row(app, user_id)
        csrf = await _anon_csrf(client)
        login_body = {
            "email": user.email,
            "password": MEMBER_PASSWORD,
            "keep_logged_in": False,
            "device_name": "csrf-device",
            "device_type": "desktop_web",
        }
        missing = await client.post("/api/v1/auth/login", json=login_body)
        assert missing.status_code == 403
        assert missing.json()["error"]["code"] == "CSRF_MISSING"
        wrong = await client.post(
            "/api/v1/auth/login", json=login_body, headers={"X-CSRF-Token": "not-it"}
        )
        assert wrong.status_code == 403
        assert wrong.json()["error"]["code"] == "CSRF_INVALID"
        assert await _session_count(app, user_id) == 0
        success = await client.post(
            "/api/v1/auth/login", json=login_body, headers={"X-CSRF-Token": csrf}
        )
        assert success.status_code == 200
        session_csrf = success.json()["data"]["csrf_token"]
        no_csrf_logout = await client.post("/api/v1/auth/logout")
        assert no_csrf_logout.status_code == 403
        wrong_logout = await client.post(
            "/api/v1/auth/logout", headers={"X-CSRF-Token": csrf}
        )
        assert wrong_logout.status_code == 403
        assert wrong_logout.json()["error"]["code"] == "CSRF_INVALID"
        ok_logout = await client.post(
            "/api/v1/auth/logout", headers={"X-CSRF-Token": session_csrf}
        )
        assert ok_logout.status_code == 200


@pytest.mark.asyncio
async def test_invalid_credentials_neutral_and_suspended_only_after_password(
    isolated_test_database_url,
) -> None:
    async with _api(isolated_test_database_url) as (app, client, _settings_value):
        active_id = await _create_user(app, tag="active")
        suspended_id = await _create_user(app, tag="suspended", status="suspended")
        active = await _user_row(app, active_id)
        suspended = await _user_row(app, suspended_id)
        csrf = await _anon_csrf(client)

        unknown = await _login(
            client,
            email=f"m201_unknown_{uuid4().hex[:6]}@example.test",
            password=MEMBER_PASSWORD,
            csrf=csrf,
        )
        wrong_active = await _login(
            client, email=active.email, password="Wrong-Password-2026!", csrf=csrf
        )
        wrong_suspended = await _login(
            client, email=suspended.email, password="Wrong-Password-2026!", csrf=csrf
        )
        assert unknown.status_code == 401
        assert wrong_active.status_code == 401
        assert wrong_suspended.status_code == 401
        messages = {
            unknown.json()["error"]["message"],
            wrong_active.json()["error"]["message"],
            wrong_suspended.json()["error"]["message"],
        }
        assert messages == {"登录信息不正确，请重试或找回密码"}
        assert all(
            resp.json()["error"]["code"] == "INVALID_CREDENTIALS"
            for resp in (unknown, wrong_active, wrong_suspended)
        )
        assert "ACCOUNT_SUSPENDED" not in wrong_suspended.text

        suspended_ok = await _login(
            client, email=suspended.email, password=MEMBER_PASSWORD, csrf=csrf
        )
        assert suspended_ok.status_code == 403
        assert suspended_ok.json()["error"]["code"] == "ACCOUNT_SUSPENDED"
        assert "jw_sid" not in client.cookies
        active_ok = await _login(
            client, email=active.email, password=MEMBER_PASSWORD, csrf=csrf
        )
        assert active_ok.status_code == 200
        assert active_ok.json()["data"]["status"] == "authenticated"


@pytest.mark.asyncio
async def test_login_rate_limit_returns_429_retry_after_and_resets(
    isolated_test_database_url,
) -> None:
    async with _api(isolated_test_database_url) as (app, client, _settings_value):
        user_id = await _create_user(app, tag="rate")
        user = await _user_row(app, user_id)
        fake_now = [1000.0]
        app.state.rate_limiter = RateLimiter(
            max_account_failures=5,
            max_ip_failures=20,
            window_seconds=900,
            clock=lambda: fake_now[0],
        )
        csrf = await _anon_csrf(client)
        for _ in range(5):
            failed = await _login(
                client,
                email=user.email,
                password="Wrong-Password-2026!",
                csrf=csrf,
            )
            assert failed.status_code == 401
        limited = await _login(
            client, email=user.email, password="Wrong-Password-2026!", csrf=csrf
        )
        assert limited.status_code == 429
        error = limited.json()["error"]
        assert error["code"] == "RATE_LIMITED"
        assert error["retry_after_sec"] and error["retry_after_sec"] > 0
        assert int(limited.headers["Retry-After"]) > 0
        even_correct = await _login(
            client, email=user.email, password=MEMBER_PASSWORD, csrf=csrf
        )
        assert even_correct.status_code == 429
        fake_now[0] += 901
        recovered = await _login(
            client, email=user.email, password=MEMBER_PASSWORD, csrf=csrf
        )
        assert recovered.status_code == 200
        assert recovered.json()["data"]["status"] == "authenticated"


@pytest.mark.asyncio
async def test_admin_bootstrap_totp_setup_login_admin_access_and_recovery_codes(
    isolated_test_database_url,
) -> None:
    async with _api(isolated_test_database_url) as (app, client, _settings_value):
        factory = app.state.db.session_factory
        admin_email = f"m201_admin_{uuid4().hex[:8]}@example.test"
        admin = await create_first_admin(
            factory, email=admin_email, password=ADMIN_PASSWORD
        )
        admin_id = int(admin.id)
        with pytest.raises(BootstrapError) as exc:
            await create_first_admin(
                factory,
                email=f"m201_admin2_{uuid4().hex[:8]}@example.test",
                password=ADMIN_PASSWORD,
            )
        assert str(exc.value) == "admin_already_exists"

        csrf = await _anon_csrf(client)
        first_login = await _login(
            client, email=admin_email, password=ADMIN_PASSWORD, csrf=csrf, keep_logged_in=True
        )
        assert first_login.status_code == 200
        first_data = first_login.json()["data"]
        assert first_data["status"] == "totp_setup_required"
        first_csrf = first_data["csrf_token"]
        assert "jw_sid" in client.cookies
        blocked = await client.get("/api/v1/admin/overview")
        assert blocked.status_code == 403
        assert blocked.json()["error"]["code"] == "TOTP_SETUP_REQUIRED"

        setup = await client.post(
            "/api/v1/me/totp/setup",
            json={"current_password": ADMIN_PASSWORD},
            headers={"X-CSRF-Token": first_csrf},
        )
        assert setup.status_code == 200
        secret = setup.json()["data"]["secret"]
        assert setup.json()["data"]["otpauth_uri"].startswith("otpauth://totp/")
        async with factory() as session:
            row = await session.get(User, admin_id)
            assert row is not None
            assert row.totp_enabled_at is None
            assert row.totp_secret_enc is not None
            assert secret.encode() not in bytes(row.totp_secret_enc)

        current_code = pyotp.TOTP(secret).now()
        confirm = await client.post(
            "/api/v1/me/totp/confirm",
            json={"totp_code": current_code},
            headers={"X-CSRF-Token": first_csrf},
        )
        assert confirm.status_code == 200
        confirm_data = confirm.json()["data"]
        recovery_codes = confirm_data["recovery_codes"]
        assert len(recovery_codes) == 8
        assert len(set(recovery_codes)) == 8
        async with factory() as session:
            row = await session.get(User, admin_id)
            assert row is not None
            assert row.totp_enabled_at is not None
            assert row.recovery_codes_hash is not None
            assert len(row.recovery_codes_hash) == 8
            assert all(len(value) == 64 for value in row.recovery_codes_hash)
            assert recovery_codes[0] not in row.recovery_codes_hash
        assert await _session_count(app, admin_id, active_only=True) == 0
        after_confirm = await client.get("/api/v1/me")
        assert after_confirm.status_code == 401

        # 重新登录：必须通过 TOTP 动态码挑战，密码登录不直接下发会话。
        anon = await _anon_csrf(client)
        challenge_login = await _login(
            client, email=admin_email, password=ADMIN_PASSWORD, csrf=anon
        )
        assert challenge_login.status_code == 200
        challenge_data = challenge_login.json()["data"]
        assert challenge_data["status"] == "totp_required"
        challenge_token = challenge_data["challenge_token"]
        assert "jw_sid" not in client.cookies
        no_csrf_totp = await client.post(
            "/api/v1/auth/login/totp",
            json={"challenge_token": challenge_token, "totp_or_recovery_code": current_code},
        )
        assert no_csrf_totp.status_code == 403
        totp_login = await client.post(
            "/api/v1/auth/login/totp",
            json={
                "challenge_token": challenge_token,
                "totp_or_recovery_code": pyotp.TOTP(secret).now(),
            },
            headers={"X-CSRF-Token": anon},
        )
        assert totp_login.status_code == 200
        totp_data = totp_login.json()["data"]
        assert totp_data["status"] == "authenticated"
        assert totp_data["user"]["role"] == "admin"
        assert totp_data["user"]["totp_enabled"] is True
        session_csrf = totp_data["csrf_token"]
        overview = await client.get("/api/v1/admin/overview")
        assert overview.status_code == 200
        assert overview.json()["data"]["admin"]["role"] == "admin"
        assert overview.json()["data"]["admin"]["totp_enabled"] is True
        logout = await client.post(
            "/api/v1/auth/logout", headers={"X-CSRF-Token": session_csrf}
        )
        assert logout.status_code == 200

        # 一次性恢复码：首次可用并消耗；再次复用被拒。
        anon = await _anon_csrf(client)
        login_again = await _login(
            client, email=admin_email, password=ADMIN_PASSWORD, csrf=anon
        )
        challenge_again = login_again.json()["data"]["challenge_token"]
        recovery_used = await client.post(
            "/api/v1/auth/login/totp",
            json={
                "challenge_token": challenge_again,
                "totp_or_recovery_code": recovery_codes[0],
            },
            headers={"X-CSRF-Token": anon},
        )
        assert recovery_used.status_code == 200
        used_session_csrf = recovery_used.json()["data"]["csrf_token"]
        async with factory() as session:
            row = await session.get(User, admin_id)
            assert row is not None and len(row.recovery_codes_hash) == 7
        logout2 = await client.post(
            "/api/v1/auth/logout", headers={"X-CSRF-Token": used_session_csrf}
        )
        assert logout2.status_code == 200
        anon = await _anon_csrf(client)
        login_third = await _login(
            client, email=admin_email, password=ADMIN_PASSWORD, csrf=anon
        )
        challenge_third = login_third.json()["data"]["challenge_token"]
        reused = await client.post(
            "/api/v1/auth/login/totp",
            json={
                "challenge_token": challenge_third,
                "totp_or_recovery_code": recovery_codes[0],
            },
            headers={"X-CSRF-Token": anon},
        )
        assert reused.status_code == 401
        assert reused.json()["error"]["code"] == "INVALID_TOTP"
        assert await _session_count(app, admin_id, active_only=True) == 0
