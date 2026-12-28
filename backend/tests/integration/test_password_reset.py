"""M2-02 找回密码：防枚举、只读验链、令牌替换/过期/单次与并发安全通知。"""

from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db.models.user import User, UserDevice, UserSession, VerificationToken
from auth_helpers import (
    MEMBER_PASSWORD,
    api_app,
    create_session_tokens,
    create_user,
    extract_reset_token,
    get_anon_csrf,
    headers,
    latest_mail,
    mailbox,
    login_password,
    mutate_verification_token,
    new_client,
)

UTC = timezone.utc
RESET_MESSAGE = "如该邮箱可用，你会收到重置邮件。"
NEW_PASSWORD = "M202-New-Strong-Password-2026!"


async def _forgot(client, csrf: str, email: str):
    return await client.post(
        "/api/v1/auth/password/forgot",
        json={"email": email},
        headers=headers(csrf),
    )


async def _confirm(
    client,
    csrf: str,
    token: str,
    new_password: str,
    new_password_confirm: str | None = None,
):
    return await client.post(
        "/api/v1/auth/password/reset/confirm",
        json={
            "reset_token": token,
            "new_password": new_password,
            "new_password_confirm": (
                new_password if new_password_confirm is None else new_password_confirm
            ),
        },
        headers=headers(csrf),
    )


async def _verify(client, token: str):
    return await client.get(
        "/api/v1/auth/password/reset/verify", params={"token": token}
    )


async def _request_reset_and_token(app, client, csrf: str, email: str) -> str:
    response = await _forgot(client, csrf, email)
    assert response.status_code == 200, response.text
    message = latest_mail(app, to=email, category="email_security")
    assert message is not None
    return extract_reset_token(message.body)


@pytest.mark.asyncio
async def test_forgot_password_is_generic_and_only_active_accounts_get_mail(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, client, _settings):
        active = await create_user(app, tag="forgot_active")
        suspended = await create_user(
            app, tag="forgot_suspended", status="suspended"
        )
        unknown_email = f"m202_unknown_{uuid4().hex[:8]}@example.test"
        csrf = await get_anon_csrf(client)

        responses = [
            await _forgot(client, csrf, active.email),
            await _forgot(client, csrf, suspended.email),
            await _forgot(client, csrf, unknown_email),
        ]
        for response in responses:
            assert response.status_code == 200
            assert response.json()["data"] == {"message": RESET_MESSAGE}

        active_mails = mailbox(app, to=active.email)
        assert len(active_mails) == 1
        assert active_mails[0].category == "email_security"
        assert "重置密码" in active_mails[0].subject
        token = extract_reset_token(active_mails[0].body)
        assert token not in active_mails[0].subject
        assert not mailbox(app, to=suspended.email)
        assert not mailbox(app, to=unknown_email)

        async with app.state.db.session_factory() as session:
            row = await session.scalar(
                select(VerificationToken).where(
                    VerificationToken.purpose == "password_reset",
                    VerificationToken.target_email == active.email,
                )
            )
            assert row is not None
            assert row.token_hash == hashlib.sha256(token.encode()).hexdigest()
            assert row.token_hash != token
            assert int(row.user_id) == active.id
            assert row.consumed_at is None
            assert row.invalidated_at is None
            assert 899 <= (row.expires_at - row.created_at).total_seconds() <= 901
            suspended_tokens = await session.scalar(
                select(VerificationToken).where(
                    VerificationToken.purpose == "password_reset",
                    VerificationToken.target_email == suspended.email,
                )
            )
            assert suspended_tokens is None

        missing_csv = await client.post(
            "/api/v1/auth/password/forgot", json={"email": active.email}
        )
        assert missing_csv.status_code == 403
        assert missing_csv.json()["error"]["code"] == "CSRF_MISSING"
        invalid = await _verify(client, "not-a-valid-token")
        assert invalid.status_code == 200
        assert invalid.json()["data"]["valid"] is False
        assert invalid.json()["data"]["state"] == "invalid"


@pytest.mark.asyncio
async def test_reset_link_read_only_replacement_expiry_and_single_use(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, client, _settings):
        user = await create_user(app, tag="reset_flow")
        await create_session_tokens(app, user.id, keep_logged_in=True)
        await create_session_tokens(
            app, user.id, keep_logged_in=False, device_name="pytest-second-device"
        )
        async with app.state.db.session_factory() as session:
            async with session.begin():
                devices = (
                    await session.scalars(
                        select(UserDevice).where(UserDevice.user_id == user.id)
                    )
                ).all()
                assert len(devices) >= 2
                for device in devices:
                    device.push_enabled = True
                    device.push_endpoint = "https://push.example.test/sub"
                    device.push_p256dh = "test-p256dh"
                    device.push_auth = "test-auth"
                    device.is_primary_push = True
                    device.allow_offline_cache = True

        csrf = await get_anon_csrf(client)
        first_token = await _request_reset_and_token(app, client, csrf, user.email)
        opened = await _verify(client, first_token)
        assert opened.status_code == 200
        assert opened.json()["data"]["valid"] is True
        assert opened.json()["data"]["state"] == "valid"
        opened_again = await _verify(client, first_token)
        assert opened_again.json()["data"]["valid"] is True
        async with app.state.db.session_factory() as session:
            row = await session.scalar(
                select(VerificationToken).where(
                    VerificationToken.token_hash
                    == hashlib.sha256(first_token.encode()).hexdigest()
                )
            )
            assert row is not None
            assert row.consumed_at is None
            assert row.invalidated_at is None

        second_token = await _request_reset_and_token(app, client, csrf, user.email)
        assert second_token != first_token
        replaced = await _verify(client, first_token)
        assert replaced.json()["data"]["valid"] is False
        assert replaced.json()["data"]["state"] == "replaced"
        old_confirm = await _confirm(client, csrf, first_token, NEW_PASSWORD)
        assert old_confirm.status_code == 400
        assert old_confirm.json()["error"]["code"] == "RESET_TOKEN_INVALID"

        # 打开链接和失败的新密码校验都不消费当前有效令牌。
        mismatch = await _confirm(
            client, csrf, second_token, NEW_PASSWORD, NEW_PASSWORD + "x"
        )
        assert mismatch.status_code == 400
        assert mismatch.json()["error"]["code"] == "PASSWORD_MISMATCH"
        weak = await _confirm(client, csrf, second_token, "short")
        assert weak.status_code == 400
        assert weak.json()["error"]["code"] == "PASSWORD_TOO_SHORT"
        common = await _confirm(client, csrf, second_token, "password123456789")
        assert common.status_code == 400
        assert common.json()["error"]["code"] == "PASSWORD_COMMON"
        still_valid = await _verify(client, second_token)
        assert still_valid.json()["data"]["valid"] is True

        no_csrf = await client.post(
            "/api/v1/auth/password/reset/confirm",
            json={
                "reset_token": second_token,
                "new_password": NEW_PASSWORD,
                "new_password_confirm": NEW_PASSWORD,
            },
        )
        assert no_csrf.status_code == 403
        assert no_csrf.json()["error"]["code"] == "CSRF_MISSING"

        success = await _confirm(client, csrf, second_token, NEW_PASSWORD)
        assert success.status_code == 200, success.text
        assert success.json()["data"]["reset"] is True
        assert not any(
            value.startswith("jw_sid=")
            for value in success.headers.get_list("set-cookie")
        )

        used = await _verify(client, second_token)
        assert used.json()["data"]["valid"] is False
        assert used.json()["data"]["state"] == "used"
        replay = await _confirm(client, csrf, second_token, NEW_PASSWORD)
        assert replay.status_code == 400
        assert replay.json()["error"]["code"] == "RESET_TOKEN_INVALID"

        async with app.state.db.session_factory() as session:
            user_row = await session.get(User, user.id)
            assert user_row is not None
            active_sessions = (
                await session.scalars(
                    select(UserSession).where(
                        UserSession.user_id == user.id,
                        UserSession.revoked_at.is_(None),
                    )
                )
            ).all()
            assert active_sessions == []
            devices = (
                await session.scalars(
                    select(UserDevice).where(UserDevice.user_id == user.id)
                )
            ).all()
            assert devices
            for device in devices:
                assert device.push_enabled is False
                assert device.push_endpoint is None
                assert device.push_p256dh is None
                assert device.push_auth is None
                assert device.is_primary_push is False

        notices = [
            message
            for message in mailbox(app, to=user.email, category="email_security")
            if "密码已重置" in message.subject
        ]
        assert len(notices) == 1
        assert "旧会话与推送绑定已撤销" in notices[0].body

        login_client = new_client(app)
        try:
            login_csrf = await get_anon_csrf(login_client)
            old_login = await login_password(
                login_client,
                login_csrf,
                email=user.email,
                password=MEMBER_PASSWORD,
            )
            assert old_login.status_code == 401
            assert old_login.json()["error"]["code"] == "INVALID_CREDENTIALS"
            new_login = await login_password(
                login_client,
                login_csrf,
                email=user.email,
                password=NEW_PASSWORD,
            )
            assert new_login.status_code == 200, new_login.text
            assert new_login.json()["data"]["status"] == "authenticated"
        finally:
            await login_client.aclose()


@pytest.mark.asyncio
async def test_reset_token_expires_and_suspended_accounts_cannot_reset(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, client, _settings):
        active = await create_user(app, tag="reset_expiry")
        active_to_suspend = await create_user(app, tag="reset_suspend_later")
        suspended = await create_user(
            app, tag="reset_suspended_again", status="suspended"
        )
        csrf = await get_anon_csrf(client)

        expired_token = await _request_reset_and_token(
            app, client, csrf, active.email
        )
        async with app.state.db.session_factory() as session:
            row = await session.scalar(
                select(VerificationToken).where(
                    VerificationToken.token_hash
                    == hashlib.sha256(expired_token.encode()).hexdigest()
                )
            )
            assert row is not None
            row_id = int(row.id)
            active_user = await session.get(User, active.id)
            assert active_user is not None
            original_hash = active_user.password_hash
        await mutate_verification_token(
            app, row_id, expires_at=datetime.now(UTC) - timedelta(seconds=1)
        )
        expired = await _verify(client, expired_token)
        assert expired.json()["data"]["valid"] is False
        assert expired.json()["data"]["state"] == "expired"
        expired_confirm = await _confirm(
            client, csrf, expired_token, NEW_PASSWORD
        )
        assert expired_confirm.status_code == 400
        assert expired_confirm.json()["error"]["code"] == "RESET_TOKEN_INVALID"

        later_token = await _request_reset_and_token(
            app, client, csrf, active_to_suspend.email
        )
        async with app.state.db.session_factory() as session:
            async with session.begin():
                row = await session.get(User, active_to_suspend.id)
                assert row is not None
                row.status = "suspended"
        suspended_verify = await _verify(client, later_token)
        assert suspended_verify.json()["data"]["valid"] is False
        assert suspended_verify.json()["data"]["state"] == "invalid"
        suspended_confirm = await _confirm(
            client, csrf, later_token, NEW_PASSWORD
        )
        assert suspended_confirm.status_code == 400
        assert suspended_confirm.json()["error"]["code"] == "RESET_TOKEN_INVALID"

        before_notices = len(
            [
                message
                for message in mailbox(app, to=active_to_suspend.email)
                if "密码已重置" in message.subject
            ]
        )
        no_mail_count = len(mailbox(app, to=suspended.email))
        generic = await _forgot(client, csrf, suspended.email)
        assert generic.status_code == 200
        assert generic.json()["data"] == {"message": RESET_MESSAGE}
        assert len(mailbox(app, to=suspended.email)) == no_mail_count
        assert before_notices == 0

        async with app.state.db.session_factory() as session:
            expired_user = await session.get(User, active.id)
            assert expired_user is not None
            assert expired_user.password_hash == original_hash
            forbidden_user = await session.get(User, active_to_suspend.id)
            assert forbidden_user is not None
            assert forbidden_user.status == "suspended"
            suspended_row = await session.get(User, suspended.id)
            assert suspended_row is not None
            assert suspended_row.status == "suspended"
        assert not mailbox(app, to=suspended.email, category="email_otp")


@pytest.mark.asyncio
async def test_concurrent_reset_confirms_only_one_succeeds_and_one_notice(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, client, _settings):
        user = await create_user(app, tag="reset_concurrent")
        await create_session_tokens(app, user.id)
        csrf_one = await get_anon_csrf(client)
        token = await _request_reset_and_token(app, client, csrf_one, user.email)

        client_two = new_client(app)
        try:
            csrf_two = await get_anon_csrf(client_two)
            password_one = "M202-Concurrent-Password-One-2026!"
            password_two = "M202-Concurrent-Password-Two-2026!"
            responses = await asyncio.gather(
                _confirm(client, csrf_one, token, password_one),
                _confirm(client_two, csrf_two, token, password_two),
            )
        finally:
            await client_two.aclose()

        statuses = sorted(response.status_code for response in responses)
        assert statuses == [200, 400]
        winners = [response for response in responses if response.status_code == 200]
        losers = [response for response in responses if response.status_code == 400]
        assert len(winners) == 1 and len(losers) == 1
        winner = winners[0]
        assert winner.json()["data"]["reset"] is True
        loser = losers[0]
        assert loser.json()["error"]["code"] == "RESET_TOKEN_INVALID"

        notices = [
            message
            for message in mailbox(app, to=user.email, category="email_security")
            if "密码已重置" in message.subject
        ]
        assert len(notices) == 1
        async with app.state.db.session_factory() as session:
            active_sessions = (
                await session.scalars(
                    select(UserSession).where(
                        UserSession.user_id == user.id,
                        UserSession.revoked_at.is_(None),
                    )
                )
            ).all()
            assert active_sessions == []

        # 只有一个新密码生效；失败方的新密码不能登录，账号也没有被恢复成停用前的状态。
        winner_password = (
            "M202-Concurrent-Password-One-2026!"
            if responses[0].status_code == 200
            else "M202-Concurrent-Password-Two-2026!"
        )
        loser_password = (
            "M202-Concurrent-Password-Two-2026!"
            if responses[0].status_code == 200
            else "M202-Concurrent-Password-One-2026!"
        )
        login_client = new_client(app)
        try:
            login_csrf = await get_anon_csrf(login_client)
            failed = await login_password(
                login_client,
                login_csrf,
                email=user.email,
                password=loser_password,
            )
            assert failed.status_code == 401
            accepted = await login_password(
                login_client,
                login_csrf,
                email=user.email,
                password=winner_password,
            )
            assert accepted.status_code == 200, accepted.text
        finally:
            await login_client.aclose()


@pytest.mark.asyncio
async def test_password_forgot_is_rate_limited_per_email(
    isolated_test_database_url,
) -> None:
    async with api_app(
        isolated_test_database_url,
        overrides={
            "password_reset_email_limit": 2,
            "password_reset_ip_limit": 100,
        },
    ) as (app, client, _settings):
        csrf = await get_anon_csrf(client)
        email = f"m202_rate_limit_{uuid4().hex[:8]}@example.test"
        first = await _forgot(client, csrf, email)
        second = await _forgot(client, csrf, email)
        assert first.status_code == 200
        assert second.status_code == 200
        third = await _forgot(client, csrf, email)
        assert third.status_code == 429
        assert third.json()["error"]["code"] == "RATE_LIMITED"
        assert third.json()["error"]["retry_after_sec"] > 0
        assert int(third.headers["Retry-After"]) > 0
        assert not mailbox(app, to=email)
