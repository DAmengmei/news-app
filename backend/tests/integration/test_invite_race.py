"""M2-02 邀请码并发兑换、管理员邀请管理与失效状态测试。"""

from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.db.models.user import Invite, User, VerificationToken
from auth_helpers import (
    MEMBER_PASSWORD,
    api_app,
    create_invite_via_service,
    create_session_tokens,
    create_user,
    extract_otp,
    get_anon_csrf,
    headers,
    latest_mail,
    new_client,
    register_complete,
    register_start,
    register_verify,
)

UTC = timezone.utc
INVITE_UNAVAILABLE_MESSAGE = "邀请码不可用，请联系邀请人"


async def _ticket_for(
    app, client, *, invite_code: str, email: str
) -> tuple[str, str]:
    csrf = await get_anon_csrf(client)
    start = await register_start(
        client, csrf, invite_code=invite_code, email=email
    )
    assert start.status_code == 200, start.text
    message = latest_mail(app, to=email, category="email_otp")
    assert message is not None
    verified = await register_verify(
        client, csrf, email=email, otp_code=extract_otp(message.body)
    )
    assert verified.status_code == 200, verified.text
    return csrf, verified.json()["data"]["register_ticket"]


@pytest.mark.asyncio
async def test_two_concurrent_completions_only_one_redeems_invite(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, _client, _settings):
        admin = await create_user(
            app, tag="race_admin", role="admin", totp_enabled=True
        )
        invite_id, invite_code = await create_invite_via_service(
            app, admin_user_id=admin.id, note="m202-race-invite"
        )
        email_a = f"m202_race_a_{uuid4().hex[:8]}@example.test"
        email_b = f"m202_race_b_{uuid4().hex[:8]}@example.test"
        client_a = new_client(app)
        client_b = new_client(app)
        try:
            csrf_a, ticket_a = await _ticket_for(
                app, client_a, invite_code=invite_code, email=email_a
            )
            csrf_b, ticket_b = await _ticket_for(
                app, client_b, invite_code=invite_code, email=email_b
            )
            responses = await asyncio.gather(
                register_complete(
                    client_a,
                    csrf_a,
                    invite_code=invite_code,
                    register_ticket=ticket_a,
                    password=MEMBER_PASSWORD,
                    device_name="race-a",
                ),
                register_complete(
                    client_b,
                    csrf_b,
                    invite_code=invite_code,
                    register_ticket=ticket_b,
                    password=MEMBER_PASSWORD,
                    device_name="race-b",
                ),
            )
        finally:
            await client_a.aclose()
            await client_b.aclose()

        statuses = sorted(response.status_code for response in responses)
        assert statuses == [200, 409]
        loser = next(response for response in responses if response.status_code == 409)
        assert loser.json()["error"]["code"] == "INVITE_ALREADY_USED"

        async with app.state.db.session_factory() as session:
            invite = await session.get(Invite, invite_id)
            assert invite is not None
            assert invite.status == "redeemed"
            assert invite.redeemed_by_user_id is not None
            assert invite.redeemed_at is not None
            users = (
                await session.scalars(
                    select(User).where(User.email.in_([email_a, email_b]))
                )
            ).all()
            assert len(users) == 1
            assert int(users[0].id) == int(invite.redeemed_by_user_id)

        normalized = "".join(
            ch for ch in invite_code.upper() if ch.isalnum()
        )
        assert invite.code_hash == hashlib.sha256(normalized.encode()).hexdigest()
        assert invite.code_hash != invite_code


@pytest.mark.asyncio
async def test_admin_invite_create_list_revoke_and_plaintext_once(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, client, _settings):
        admin = await create_user(
            app, tag="invite_admin", role="admin", totp_enabled=True
        )
        session_token, csrf = await create_session_tokens(
            app, admin.id, keep_logged_in=True
        )
        client.cookies.set("jw_sid", session_token)

        created = await client.post(
            "/api/v1/admin/invites",
            json={"note": "m202-admin-created"},
            headers=headers(csrf),
        )
        assert created.status_code == 200, created.text
        body = created.json()["data"]
        invite_payload = body["invite"]
        invite_id = int(invite_payload["id"])
        code = invite_payload["code"]
        assert invite_payload["status"] == "active"
        assert invite_payload["note"] == "m202-admin-created"
        assert "仅显示" in body["message"]

        listing = await client.get("/api/v1/admin/invites")
        assert listing.status_code == 200
        items = listing.json()["data"]["items"]
        listed = next(item for item in items if int(item["id"]) == invite_id)
        assert listed["status"] == "active"
        assert "code" not in listed
        assert listed["code_prefix"] == invite_payload["code_prefix"]

        check = await client.get(f"/api/v1/auth/invites/{code}/check")
        assert check.status_code == 200
        assert check.json()["data"] == {"available": True}

        async with app.state.db.session_factory() as session:
            row = await session.get(Invite, invite_id)
            assert row is not None
            normalized = "".join(ch for ch in code.upper() if ch.isalnum())
            assert row.code_hash == hashlib.sha256(normalized.encode()).hexdigest()
            assert row.code_hash != normalized
            assert row.code_prefix == normalized[:6]
            assert int(row.created_by_user_id) == admin.id
            delta = row.expires_at - datetime.now(UTC)
            assert timedelta(hours=47) < delta <= timedelta(hours=48, minutes=1)

        revoked = await client.delete(
            f"/api/v1/admin/invites/{invite_id}", headers=headers(csrf)
        )
        assert revoked.status_code == 200, revoked.text
        assert revoked.json()["data"]["revoked"] is True
        assert revoked.json()["data"]["invite"]["status"] == "revoked"
        check_after = await client.get(f"/api/v1/auth/invites/{code}/check")
        assert check_after.json()["data"] == {"available": False}
        again = await client.delete(
            f"/api/v1/admin/invites/{invite_id}", headers=headers(csrf)
        )
        assert again.status_code == 409
        assert again.json()["error"]["code"] == "INVITE_NOT_REVOCABLE"

        listing_after = await client.get("/api/v1/admin/invites")
        listed_after = next(
            item
            for item in listing_after.json()["data"]["items"]
            if int(item["id"]) == invite_id
        )
        assert listed_after["status"] == "revoked"


@pytest.mark.asyncio
async def test_admin_invite_endpoints_require_admin_and_totp(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, _client, _settings):
        member = await create_user(app, tag="invite_member")
        admin_without_totp = await create_user(
            app, tag="invite_no_totp", role="admin", totp_enabled=False
        )
        for user, expected_code in (
            (member, "ADMIN_REQUIRED"),
            (admin_without_totp, "TOTP_SETUP_REQUIRED"),
        ):
            client = new_client(app)
            try:
                session_token, csrf = await create_session_tokens(app, user.id)
                client.cookies.set("jw_sid", session_token)
                listing = await client.get("/api/v1/admin/invites")
                assert listing.status_code == 403
                assert listing.json()["error"]["code"] == expected_code
                created = await client.post(
                    "/api/v1/admin/invites",
                    json={"note": "m202-denied"},
                    headers=headers(csrf),
                )
                assert created.status_code == 403
                assert created.json()["error"]["code"] == expected_code
            finally:
                await client.aclose()


@pytest.mark.asyncio
async def test_invite_check_and_register_start_are_uniform_when_unavailable(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, client, _settings):
        admin = await create_user(
            app, tag="invite_expired_admin", role="admin", totp_enabled=True
        )
        expired_id, expired_code = await create_invite_via_service(
            app, admin_user_id=admin.id, note="m202-expired-invite"
        )
        async with app.state.db.session_factory() as session:
            async with session.begin():
                row = await session.get(Invite, expired_id)
                assert row is not None
                row.expires_at = datetime.now(UTC) - timedelta(seconds=1)

        client_with_admin = new_client(app)
        try:
            session_token, csrf = await create_session_tokens(app, admin.id)
            client_with_admin.cookies.set("jw_sid", session_token)
            listing = await client_with_admin.get("/api/v1/admin/invites")
            listed = next(
                item
                for item in listing.json()["data"]["items"]
                if int(item["id"]) == expired_id
            )
            assert listed["status"] == "expired"
        finally:
            await client_with_admin.aclose()

        check_expired = await client.get(
            f"/api/v1/auth/invites/{expired_code}/check"
        )
        assert check_expired.status_code == 200
        assert check_expired.json()["data"] == {"available": False}
        check_unknown = await client.get("/api/v1/auth/invites/NOPE-NOPE/check")
        assert check_unknown.json()["data"] == {"available": False}

        anon = await get_anon_csrf(client)
        for bad_code in (expired_code, "NOPE-NOPE"):
            started = await register_start(
                client,
                anon,
                invite_code=bad_code,
                email=f"m202_bad_invite_{uuid4().hex[:6]}@example.test",
            )
            assert started.status_code == 400
            assert started.json()["error"]["code"] == "INVITE_UNAVAILABLE"
            assert started.json()["error"]["message"] == INVITE_UNAVAILABLE_MESSAGE
            assert "expired" not in started.text.lower()


@pytest.mark.asyncio
async def test_failed_registration_does_not_consume_invite_or_ticket(
    isolated_test_database_url,
) -> None:
    async with api_app(isolated_test_database_url) as (app, client, _settings):
        admin = await create_user(
            app, tag="failure_admin", role="admin", totp_enabled=True
        )
        invite_id, invite_code = await create_invite_via_service(
            app, admin_user_id=admin.id, note="m202-failure-invite"
        )
        email = f"m202_failure_{uuid4().hex[:8]}@example.test"
        csrf = await get_anon_csrf(client)
        started = await register_start(
            client, csrf, invite_code=invite_code, email=email
        )
        assert started.status_code == 200
        otp_mail = latest_mail(app, to=email, category="email_otp")
        assert otp_mail is not None
        verified = await register_verify(
            client, csrf, email=email, otp_code=extract_otp(otp_mail.body)
        )
        assert verified.status_code == 200
        ticket = verified.json()["data"]["register_ticket"]

        # 1) 两次密码不一致：不得消耗邀请或票据。
        mismatch = await register_complete(
            client,
            csrf,
            invite_code=invite_code,
            register_ticket=ticket,
            password=MEMBER_PASSWORD,
            password_confirm=MEMBER_PASSWORD + "x",
        )
        assert mismatch.status_code == 400
        assert mismatch.json()["error"]["code"] == "PASSWORD_MISMATCH"

        # 2) 忽略票据（测试内直接制造邮箱占用竞态）：建号失败不得消耗邀请。
        conflicting = await create_user(
            app, tag="conflict", email=email, password="Existing-Password-2026!"
        )
        duplicate = await register_complete(
            client,
            csrf,
            invite_code=invite_code,
            register_ticket=ticket,
            password=MEMBER_PASSWORD,
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["error"]["code"] == "EMAIL_ALREADY_REGISTERED"

        async with app.state.db.session_factory() as session:
            async with session.begin():
                invite_row = await session.get(Invite, invite_id)
                assert invite_row is not None
                assert invite_row.status == "active"
                ticket_row = await session.scalar(
                    select(VerificationToken)
                    .where(
                        VerificationToken.purpose == "register_ticket",
                        VerificationToken.target_email == email,
                    )
                    .order_by(VerificationToken.id.desc())
                )
                assert ticket_row is not None
                assert ticket_row.consumed_at is None
                await session.execute(delete(User).where(User.id == conflicting.id))

        check = await client.get(f"/api/v1/auth/invites/{invite_code}/check")
        assert check.json()["data"] == {"available": True}

        # 失败事务回滚后，票据与邀请均可继续用于完成建号。
        success = await register_complete(
            client,
            csrf,
            invite_code=invite_code,
            register_ticket=ticket,
            password=MEMBER_PASSWORD,
        )
        assert success.status_code == 200, success.text
        assert success.json()["data"]["user"]["email"] == email
