"""M2-02 受邀注册：OTP 生命周期、邮箱枚举防护、建号与偏好引导测试。"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db.models.user import (
    Invite,
    User,
    UserPreference,
    UserSession,
    VerificationToken,
)
from auth_helpers import (
    MEMBER_PASSWORD,
    api_app,
    create_invite_via_service,
    create_user,
    extract_otp,
    get_anon_csrf,
    headers,
    latest_mail,
    mailbox,
    mutate_verification_token,
    new_client,
    register_complete,
    register_start,
    register_verify,
)

UTC = timezone.utc


async def _invite(app, note: str) -> tuple[int, str]:
    admin = await create_user(
        app, tag=f"reg_admin_{uuid4().hex[:6]}", role="admin", totp_enabled=True
    )
    return await create_invite_via_service(
        app, admin_user_id=admin.id, note=f"m202-{note}"
    )


@pytest.mark.asyncio
async def test_registration_otp_ttl_resend_cooldown_and_new_code_invalidates_old(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, client, _settings):
        _invite_id, invite_code = await _invite(app, "otp")
        email = f"m202_otp_{uuid4().hex[:8]}@example.test"
        csrf = await get_anon_csrf(client)

        first = await register_start(
            client, csrf, invite_code=invite_code, email=email
        )
        assert first.status_code == 200, first.text
        first_data = first.json()["data"]
        assert first_data["expires_in_sec"] == 600
        assert first_data["resend_cooldown_sec"] == 60
        assert first_data["message"] == (
            "如果该邮箱可以完成注册，验证码将发送到该邮箱；如该邮箱已注册，你会收到登录指引。"
        )

        first_mail = latest_mail(app, to=email, category="email_otp")
        assert first_mail is not None
        first_code = extract_otp(first_mail.body)
        async with app.state.db.session_factory() as session:
            token1 = await session.scalar(
                select(VerificationToken).where(
                    VerificationToken.target_email == email,
                    VerificationToken.purpose == "register_otp",
                )
            )
            assert token1 is not None
            token1_id = int(token1.id)
            assert token1.token_hash == hashlib.sha256(
                first_code.encode()
            ).hexdigest()
            assert token1.token_hash != first_code
            ttl = (token1.expires_at - token1.created_at).total_seconds()
            assert 599 <= ttl <= 601
            assert token1.failed_attempts == 0

        # 60 秒内重发被限流并给出 Retry-After，不发送第二封邮件。
        limited = await register_start(
            client, csrf, invite_code=invite_code, email=email
        )
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "RATE_LIMITED"
        assert int(limited.headers["Retry-After"]) > 0
        assert len(mailbox(app, to=email, category="email_otp")) == 1

        # 模拟冷却时间已过，再申请新验证码：旧码作废。
        now = datetime.now(UTC)
        await mutate_verification_token(
            app,
            token1_id,
            created_at=now - timedelta(seconds=120),
            expires_at=now + timedelta(minutes=5),
        )
        second = await register_start(
            client, csrf, invite_code=invite_code, email=email
        )
        assert second.status_code == 200, second.text
        otp_messages = mailbox(app, to=email, category="email_otp")
        assert len(otp_messages) == 2
        second_code = extract_otp(otp_messages[-1].body)
        async with app.state.db.session_factory() as session:
            old_token = await session.get(VerificationToken, token1_id)
            assert old_token is not None
            assert old_token.invalidated_at is not None
            latest_token = await session.scalar(
                select(VerificationToken)
                .where(
                    VerificationToken.target_email == email,
                    VerificationToken.purpose == "register_otp",
                    VerificationToken.id != token1_id,
                )
                .order_by(VerificationToken.id.desc())
            )
            assert latest_token is not None
            assert latest_token.invalidated_at is None
            assert latest_token.token_hash == hashlib.sha256(
                second_code.encode()
            ).hexdigest()

        old_verify = await register_verify(
            client, csrf, email=email, otp_code=first_code
        )
        assert old_verify.status_code == 400
        assert old_verify.json()["error"]["code"] == "OTP_INVALID"
        new_verify = await register_verify(
            client, csrf, email=email, otp_code=second_code
        )
        assert new_verify.status_code == 200, new_verify.text
        assert new_verify.json()["data"]["register_ticket"]


@pytest.mark.asyncio
async def test_registration_otp_invalidates_after_five_wrong_attempts(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, client, _settings):
        _invite_id, invite_code = await _invite(app, "otp-wrong")
        email = f"m202_otp_wrong_{uuid4().hex[:8]}@example.test"
        csrf = await get_anon_csrf(client)
        await register_start(client, csrf, invite_code=invite_code, email=email)
        message = latest_mail(app, to=email, category="email_otp")
        assert message is not None
        correct = extract_otp(message.body)
        wrong = "000000" if correct != "000000" else "999999"

        for attempt in range(4):
            response = await register_verify(
                client, csrf, email=email, otp_code=wrong
            )
            assert response.status_code == 400
            assert response.json()["error"]["code"] == "OTP_INVALID"
            async with app.state.db.session_factory() as session:
                row = await session.scalar(
                    select(VerificationToken)
                    .where(
                        VerificationToken.target_email == email,
                        VerificationToken.purpose == "register_otp",
                    )
                    .order_by(VerificationToken.id.desc())
                )
                assert row is not None
                assert row.failed_attempts == attempt + 1
                assert row.invalidated_at is None

        fifth = await register_verify(
            client, csrf, email=email, otp_code=wrong
        )
        assert fifth.status_code == 400
        assert fifth.json()["error"]["code"] == "OTP_INVALID"
        async with app.state.db.session_factory() as session:
            row = await session.scalar(
                select(VerificationToken)
                .where(
                    VerificationToken.target_email == email,
                    VerificationToken.purpose == "register_otp",
                )
                .order_by(VerificationToken.id.desc())
            )
            assert row is not None
            assert row.failed_attempts == 5
            assert row.invalidated_at is not None

        # 正确验证码也因本次验证作废而失败。
        after = await register_verify(
            client, csrf, email=email, otp_code=correct
        )
        assert after.status_code == 400
        assert after.json()["error"]["code"] == "OTP_INVALID"


@pytest.mark.asyncio
async def test_registration_otp_expires_after_ten_minutes(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, client, _settings):
        _invite_id, invite_code = await _invite(app, "otp-expiry")
        email = f"m202_otp_expiry_{uuid4().hex[:8]}@example.test"
        csrf = await get_anon_csrf(client)
        await register_start(client, csrf, invite_code=invite_code, email=email)
        message = latest_mail(app, to=email, category="email_otp")
        assert message is not None
        async with app.state.db.session_factory() as session:
            row = await session.scalar(
                select(VerificationToken)
                .where(
                    VerificationToken.target_email == email,
                    VerificationToken.purpose == "register_otp",
                )
                .order_by(VerificationToken.id.desc())
            )
            assert row is not None
            row_id = int(row.id)
        await mutate_verification_token(
            app, row_id, expires_at=datetime.now(UTC) - timedelta(seconds=1)
        )
        expired = await register_verify(
            client, csrf, email=email, otp_code=extract_otp(message.body)
        )
        assert expired.status_code == 400
        assert expired.json()["error"]["code"] == "OTP_INVALID"


@pytest.mark.asyncio
async def test_registration_existing_email_gets_same_response_and_login_guidance(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, client, _settings):
        invite_id, invite_code = await _invite(app, "enumeration")
        existing = await create_user(app, tag="registered")
        fresh_email = f"m202_fresh_{uuid4().hex[:8]}@example.test"
        csrf = await get_anon_csrf(client)

        missing_terms = await register_start(
            client,
            csrf,
            invite_code=invite_code,
            email=fresh_email,
            accepted_terms=False,
        )
        assert missing_terms.status_code == 400
        assert missing_terms.json()["error"]["code"] == "TERMS_REQUIRED"
        assert not mailbox(app, to=fresh_email)

        existing_start = await register_start(
            client, csrf, invite_code=invite_code, email=existing.email
        )
        fresh_start = await register_start(
            client, csrf, invite_code=invite_code, email=fresh_email
        )
        assert existing_start.status_code == 200, existing_start.text
        assert fresh_start.status_code == 200, fresh_start.text
        assert existing_start.json()["data"] == fresh_start.json()["data"]

        existing_mail = mailbox(app, to=existing.email)
        assert len(existing_mail) == 1
        assert existing_mail[0].category == "email_security"
        assert "登录指引" in existing_mail[0].subject
        assert latest_mail(app, to=existing.email, category="email_otp") is None
        fresh_mail = latest_mail(app, to=fresh_email, category="email_otp")
        assert fresh_mail is not None

        async with app.state.db.session_factory() as session:
            existing_token = await session.scalar(
                select(VerificationToken)
                .where(
                    VerificationToken.target_email == existing.email,
                    VerificationToken.purpose == "register_otp",
                )
                .order_by(VerificationToken.id.desc())
            )
            assert existing_token is not None
            assert existing_token.invalidated_at is not None
            invite_row = await session.get(Invite, invite_id)
            assert invite_row is not None and invite_row.status == "active"

        # 已注册邮箱不能通过猜测/复用某个注册 OTP 开始建号。
        no_ticket = await register_verify(
            client, csrf, email=existing.email, otp_code="123456"
        )
        assert no_ticket.status_code == 400
        assert no_ticket.json()["error"]["code"] == "OTP_INVALID"


@pytest.mark.asyncio
async def test_registration_complete_creates_member_preferences_and_onboarding(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, client, _settings):
        invite_id, invite_code = await _invite(app, "complete")
        email = f"m202_complete_{uuid4().hex[:8]}@example.test"
        csrf = await get_anon_csrf(client)
        await register_start(client, csrf, invite_code=invite_code, email=email)
        message = latest_mail(app, to=email, category="email_otp")
        assert message is not None
        verified = await register_verify(
            client, csrf, email=email, otp_code=extract_otp(message.body)
        )
        assert verified.status_code == 200, verified.text
        ticket_data = verified.json()["data"]
        ticket = ticket_data["register_ticket"]
        assert ticket_data["expires_in_sec"] == 900
        assert ticket_data["email"] == email

        async with app.state.db.session_factory() as session:
            ticket_row = await session.scalar(
                select(VerificationToken).where(
                    VerificationToken.target_email == email,
                    VerificationToken.purpose == "register_ticket",
                )
            )
            assert ticket_row is not None
            assert ticket_row.token_hash == hashlib.sha256(
                ticket.encode()
            ).hexdigest()
            assert ticket_row.token_hash != ticket
            assert 899 <= (
                ticket_row.expires_at - ticket_row.created_at
            ).total_seconds() <= 901

        completed = await register_complete(
            client,
            csrf,
            invite_code=invite_code,
            register_ticket=ticket,
            password=MEMBER_PASSWORD,
            device_name="m202-new-device",
        )
        assert completed.status_code == 200, completed.text
        data = completed.json()["data"]
        assert data["status"] == "authenticated"
        assert data["user"]["email"] == email
        assert data["user"]["role"] == "member"
        assert data["user"]["status"] == "active"
        assert data["user"]["totp_enabled"] is False
        assert data["user"]["onboarding_completed"] is False
        assert data["keep_logged_in"] is False
        session_csrf = data["csrf_token"]
        cookie_text = next(
            value
            for value in completed.headers.get_list("set-cookie")
            if value.startswith("jw_sid=")
        )
        assert "HttpOnly" in cookie_text
        assert "Secure" in cookie_text
        assert "SameSite=Lax" in cookie_text
        assert "Path=/" in cookie_text
        assert "Max-Age" not in cookie_text
        raw_session = client.cookies.get("jw_sid")
        assert raw_session

        async with app.state.db.session_factory() as session:
            user = await session.scalar(select(User).where(User.email == email))
            assert user is not None
            assert user.email_verified_at is not None
            assert user.onboarding_completed is False
            preference = await session.get(UserPreference, int(user.id))
            assert preference is not None
            assert preference.timezone == "Asia/Shanghai"
            assert preference.version == 1
            assert preference.slot_morning_enabled is True
            assert int(preference.slot_morning.hour) == 7
            invite_row = await session.get(Invite, invite_id)
            assert invite_row is not None
            assert invite_row.status == "redeemed"
            assert int(invite_row.redeemed_by_user_id) == int(user.id)
            ticket_after = await session.scalar(
                select(VerificationToken).where(
                    VerificationToken.target_email == email,
                    VerificationToken.purpose == "register_ticket",
                )
            )
            assert ticket_after is not None and ticket_after.consumed_at is not None
            session_row = await session.scalar(
                select(UserSession)
                .where(UserSession.user_id == int(user.id))
                .order_by(UserSession.id.desc())
            )
            assert session_row is not None
            assert session_row.session_token_hash == hashlib.sha256(
                raw_session.encode()
            ).hexdigest()
            assert session_row.session_token_hash != raw_session

        # 已消费票据在另一个匿名请求中不能复用。
        replay_client = new_client(app)
        try:
            replay_csrf = await get_anon_csrf(replay_client)
            replay = await register_complete(
                replay_client,
                replay_csrf,
                invite_code=invite_code,
                register_ticket=ticket,
                password=MEMBER_PASSWORD,
            )
            assert replay.status_code == 400
            assert replay.json()["error"]["code"] == "REGISTER_TICKET_INVALID"
        finally:
            await replay_client.aclose()

        # 字典与偏好基础读写。
        taxonomy = await client.get("/api/v1/meta/taxonomy")
        assert taxonomy.status_code == 200, taxonomy.text
        taxonomy_data = taxonomy.json()["data"]
        assert len(taxonomy_data["regions"]) == 3
        assert len(taxonomy_data["categories"]) == 14
        assert sum(1 for item in taxonomy_data["categories"] if item["is_legacy"]) == 8
        assert sum(
            1 for item in taxonomy_data["categories"] if not item["is_legacy"]
        ) == 6
        assert len(taxonomy_data["content_types"]) == 5

        preferences = await client.get("/api/v1/me/preferences")
        assert preferences.status_code == 200, preferences.text
        pref_data = preferences.json()["data"]
        assert pref_data["timezone"] == "Asia/Shanghai"
        assert pref_data["version"] == 1
        assert pref_data["follows"] == []
        assert pref_data["slot_morning"] == "07:30"
        assert pref_data["slot_noon"] == "12:30"
        assert pref_data["slot_evening"] == "19:30"

        follows = [
            {"target_type": "region", "target_key": "asia"},
            {"target_type": "region", "target_key": "north_america"},
            {"target_type": "region", "target_key": "europe"},
        ] + [
            {"target_type": "category", "target_key": str(category_id)}
            for category_id in range(1, 9)
        ]
        updated = await client.put(
            "/api/v1/me/preferences",
            json={"follows": follows},
            headers=headers(session_csrf),
        )
        assert updated.status_code == 200, updated.text
        updated_data = updated.json()["data"]
        assert updated_data["version"] == 2
        assert len(updated_data["follows"]) == 11
        assert {
            (item["target_type"], item["target_key"])
            for item in updated_data["follows"]
        } == {(item["target_type"], item["target_key"]) for item in follows}

        # 缺少 CSRF 的写请求被拒绝。
        missing_csrf = await client.put(
            "/api/v1/me/preferences", json={"follows": []}
        )
        assert missing_csrf.status_code == 403
        assert missing_csrf.json()["error"]["code"] == "CSRF_MISSING"

        # 非法时区、三时刻重复与非法关注项均被拒绝且不提交半成品。
        bad_timezone = await client.put(
            "/api/v1/me/preferences",
            json={"timezone": "Not/AZone"},
            headers=headers(session_csrf),
        )
        assert bad_timezone.status_code == 400
        assert bad_timezone.json()["error"]["code"] == "INVALID_TIMEZONE"
        bad_times = await client.put(
            "/api/v1/me/preferences",
            json={"slot_noon": "07:30"},
            headers=headers(session_csrf),
        )
        assert bad_times.status_code == 400
        assert bad_times.json()["error"]["code"] == "PREFERENCE_TIME_CONFLICT"
        bad_follow = await client.put(
            "/api/v1/me/preferences",
            json={"follows": [{"target_type": "category", "target_key": "999"}]},
            headers=headers(session_csrf),
        )
        assert bad_follow.status_code == 400
        assert bad_follow.json()["error"]["code"] == "INVALID_FOLLOW_TARGET"
        unchanged = await client.get("/api/v1/me/preferences")
        assert unchanged.json()["data"]["version"] == 2
        assert len(unchanged.json()["data"]["follows"]) == 11

        # 完成提醒时段保存后标记引导完成；/me 同步反映。
        slots = await client.put(
            "/api/v1/me/preferences",
            json={
                "timezone": "Asia/Tokyo",
                "slot_morning_enabled": True,
                "slot_noon_enabled": False,
                "slot_evening_enabled": True,
                "slot_morning": "08:00",
                "slot_noon": "12:00",
                "slot_evening": "20:00",
            },
            headers=headers(session_csrf),
        )
        assert slots.status_code == 200, slots.text
        assert slots.json()["data"]["version"] == 3
        done = await client.post(
            "/api/v1/me/onboarding/complete", headers=headers(session_csrf)
        )
        assert done.status_code == 200, done.text
        assert done.json()["data"]["onboarding_completed"] is True
        assert done.json()["data"]["user"]["onboarding_completed"] is True
        me = await client.get("/api/v1/me")
        assert me.json()["data"]["onboarding_completed"] is True


@pytest.mark.asyncio
async def test_changing_email_requires_new_otp_and_ticket_stays_bound(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, client, _settings):
        _invite_id_a, invite_code_a = await _invite(app, "change-a")
        _invite_id_b, invite_code_b = await _invite(app, "change-b")
        email_a = f"m202_change_a_{uuid4().hex[:8]}@example.test"
        email_b = f"m202_change_b_{uuid4().hex[:8]}@example.test"
        csrf = await get_anon_csrf(client)

        started_a = await register_start(
            client, csrf, invite_code=invite_code_a, email=email_a
        )
        started_b = await register_start(
            client, csrf, invite_code=invite_code_b, email=email_b
        )
        assert started_a.status_code == 200
        assert started_b.status_code == 200
        mail_a = latest_mail(app, to=email_a, category="email_otp")
        mail_b = latest_mail(app, to=email_b, category="email_otp")
        assert mail_a is not None and mail_b is not None
        code_a = extract_otp(mail_a.body)
        code_b = extract_otp(mail_b.body)

        # 换邮箱后，旧邮箱验证码不能验证新邮箱，必须使用新邮箱收到的码。
        wrong_email = await register_verify(
            client, csrf, email=email_b, otp_code=code_a
        )
        assert wrong_email.status_code == 400
        assert wrong_email.json()["error"]["code"] == "OTP_INVALID"
        verified_b = await register_verify(
            client, csrf, email=email_b, otp_code=code_b
        )
        assert verified_b.status_code == 200
        verified_a = await register_verify(
            client, csrf, email=email_a, otp_code=code_a
        )
        assert verified_a.status_code == 200
        ticket_a = verified_a.json()["data"]["register_ticket"]
        ticket_b = verified_b.json()["data"]["register_ticket"]

        # 两张票据各自只能创建其 target_email 对应的账号：
        # A 的票据与邀请码完成 A；B 的票据与邀请码完成 B。
        completed_a = await register_complete(
            client,
            csrf,
            invite_code=invite_code_a,
            register_ticket=ticket_a,
            password=MEMBER_PASSWORD,
        )
        assert completed_a.status_code == 200, completed_a.text
        assert completed_a.json()["data"]["user"]["email"] == email_a

        other_client = new_client(app)
        try:
            other_csrf = await get_anon_csrf(other_client)
            completed_b = await register_complete(
                other_client,
                other_csrf,
                invite_code=invite_code_b,
                register_ticket=ticket_b,
                password=MEMBER_PASSWORD,
            )
            assert completed_b.status_code == 200, completed_b.text
            assert completed_b.json()["data"]["user"]["email"] == email_b
        finally:
            await other_client.aclose()


@pytest.mark.asyncio
async def test_test_mailbox_endpoint_only_when_explicitly_enabled(
    isolated_test_database_url,
) -> None:
    async with api_app(
        isolated_test_database_url, overrides={"allow_test_mailbox": True}
    ) as (app, client, _settings):
        await app.state.mail_service.send(
            to="m202_mailbox@example.test",
            subject="测试邮件",
            body="验证码：123456",
            category="email_otp",
        )
        response = await client.get(
            "/api/v1/test/mailbox", params={"to": "m202_mailbox@example.test"}
        )
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["count"] == 1
        assert data["items"][0]["subject"] == "测试邮件"
        assert data["items"][0]["category"] == "email_otp"

    async with api_app(isolated_test_database_url) as (_app, client, _settings):
        disabled = await client.get("/api/v1/test/mailbox")
        assert disabled.status_code == 404
