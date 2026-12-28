"""M2-02 集成测试公共辅助：隔离测试库、合成用户、匿名 CSRF 与 capture 邮件。"""

from __future__ import annotations

import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

import httpx
from sqlalchemy import delete, select

from app.config import get_settings
from app.db.models.user import Invite, User, VerificationToken
from app.main import create_app
from app.security.passwords import hash_password
from app.services.mail_service import CapturedMail

UTC = timezone.utc
MEMBER_PASSWORD = "M202-Member-Test-Password-2026!"
ADMIN_PASSWORD = "M202-Admin-Test-Password-2026!"


@dataclass(slots=True)
class CreatedUser:
    id: int
    email: str
    password: str
    role: str
    status: str


def make_settings(isolated_test_database_url: str, overrides: dict | None = None):
    values = {
        "app_env": "test",
        "database_url": isolated_test_database_url,
        "db_probe_timeout_seconds": 2.0,
        "session_secret": "m202-session-secret-for-tests-32-bytes-min",
        "totp_encryption_key": "m202-totp-encryption-key-for-tests",
        "mail_mode": "capture",
        "llm_mode": "stub",
        "source_mode": "fixture",
        "push_mode": "stub",
        "registration_start_email_limit": 1000,
        "registration_start_ip_limit": 1000,
        "password_reset_email_limit": 1000,
        "password_reset_ip_limit": 1000,
        "allow_test_mailbox": False,
    }
    if overrides:
        values.update(overrides)
    return get_settings().model_copy(update=values)


async def _cleanup(app) -> None:
    async with app.state.db.session_factory() as session:
        async with session.begin():
            await session.execute(
                delete(Invite).where(Invite.note.like("m202-%"))
            )
            await session.execute(
                delete(VerificationToken).where(
                    VerificationToken.target_email.like("m202_%")
                )
            )
            await session.execute(delete(User).where(User.email.like("m202_%")))


@asynccontextmanager
async def api_app(isolated_test_database_url: str, *, overrides: dict | None = None):
    settings = make_settings(isolated_test_database_url, overrides)
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="https://testserver"
        ) as client:
            try:
                yield app, client, settings
            finally:
                await _cleanup(app)


def new_client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://testserver"
    )


async def get_anon_csrf(client: httpx.AsyncClient) -> str:
    response = await client.get("/api/v1/auth/csrf")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["mode"] == "anonymous"
    return data["csrf_token"]


def headers(csrf: str) -> dict[str, str]:
    return {"X-CSRF-Token": csrf}


async def register_start(
    client: httpx.AsyncClient,
    csrf: str,
    *,
    invite_code: str,
    email: str,
    accepted_terms: bool = True,
):
    return await client.post(
        "/api/v1/auth/register/start",
        json={
            "invite_code": invite_code,
            "email": email,
            "accepted_terms": accepted_terms,
        },
        headers=headers(csrf),
    )


async def register_verify(
    client: httpx.AsyncClient,
    csrf: str,
    *,
    email: str,
    otp_code: str,
):
    return await client.post(
        "/api/v1/auth/register/verify",
        json={"email": email, "otp_code": otp_code},
        headers=headers(csrf),
    )


async def register_complete(
    client: httpx.AsyncClient,
    csrf: str,
    *,
    invite_code: str,
    register_ticket: str,
    password: str,
    password_confirm: str | None = None,
    device_name: str = "pytest-device",
):
    return await client.post(
        "/api/v1/auth/register/complete",
        json={
            "invite_code": invite_code,
            "register_ticket": register_ticket,
            "password": password,
            "password_confirm": password if password_confirm is None else password_confirm,
            "device_name": device_name,
            "device_type": "desktop_web",
        },
        headers=headers(csrf),
    )


async def login_password(
    client: httpx.AsyncClient,
    csrf: str,
    *,
    email: str,
    password: str,
    keep_logged_in: bool = False,
):
    return await client.post(
        "/api/v1/auth/login",
        json={
            "email": email,
            "password": password,
            "keep_logged_in": keep_logged_in,
            "device_name": "pytest-login-device",
            "device_type": "desktop_web",
        },
        headers=headers(csrf),
    )


def mailbox(
    app,
    *,
    to: str | None = None,
    category: str | None = None,
) -> list[CapturedMail]:
    target = (to or "").strip().lower()
    return [
        message
        for message in app.state.mail_service.capture_outbox
        if (not target or message.to.strip().lower() == target)
        and (not category or message.category == category)
    ]


def latest_mail(
    app,
    *,
    to: str | None = None,
    category: str | None = None,
) -> CapturedMail | None:
    items = mailbox(app, to=to, category=category)
    return items[-1] if items else None


def extract_otp(body: str) -> str:
    match = re.search(r"验证码：(\d{6})", body)
    assert match is not None, body
    return match.group(1)


def extract_reset_token(body: str) -> str:
    match = re.search(r"reset-password\?token=([A-Za-z0-9_\-]+)", body)
    assert match is not None, body
    return match.group(1)


async def create_user(
    app,
    *,
    tag: str,
    email: str | None = None,
    password: str | None = None,
    role: str = "member",
    status: str = "active",
    totp_enabled: bool = False,
    onboarding_completed: bool = True,
) -> CreatedUser:
    moment = datetime.now(UTC)
    chosen_email = email or f"m202_{tag}_{uuid4().hex[:8]}@example.test"
    chosen_password = password or (
        ADMIN_PASSWORD if role == "admin" else MEMBER_PASSWORD
    )
    user = User(
        email=chosen_email,
        email_verified_at=moment,
        password_hash=hash_password(chosen_password),
        role=role,
        status=status,
        totp_enabled_at=moment if totp_enabled else None,
        onboarding_completed=onboarding_completed,
    )
    async with app.state.db.session_factory() as session:
        async with session.begin():
            session.add(user)
            await session.flush()
            user_id = int(user.id)
    return CreatedUser(
        id=user_id,
        email=chosen_email,
        password=chosen_password,
        role=role,
        status=status,
    )


async def create_invite_via_service(
    app,
    *,
    admin_user_id: int,
    note: str | None = None,
) -> tuple[int, str]:
    chosen_note = note or f"m202-invite-{uuid4().hex[:8]}"
    async with app.state.db.session_factory() as session:
        async with session.begin():
            invite, code = await app.state.invite_service.create_invite(
                session, admin_user_id=admin_user_id, note=chosen_note
            )
            invite_id = int(invite.id)
    return invite_id, code


async def create_session_tokens(
    app,
    user_id: int,
    *,
    keep_logged_in: bool = False,
    device_name: str = "pytest-helper-device",
) -> tuple[str, str]:
    async with app.state.db.session_factory() as session:
        async with session.begin():
            user = await session.get(User, int(user_id))
            assert user is not None
            bundle = await app.state.auth_service.create_session_bundle(
                session,
                user,
                keep_logged_in=keep_logged_in,
                device_name=device_name,
                device_type="desktop_web",
                user_agent="pytest-helper",
                ip_prefix_value="127.0.0.0/24",
                now=datetime.now(UTC),
            )
            return bundle.session_token, bundle.csrf_token


async def get_register_token_row(
    app, email: str
) -> VerificationToken | None:
    async with app.state.db.session_factory() as session:
        return await session.scalar(
            select(VerificationToken)
            .where(
                VerificationToken.purpose == "register_otp",
                VerificationToken.target_email == email.lower(),
            )
            .order_by(VerificationToken.id.desc())
            .limit(1)
        )


async def mutate_verification_token(app, token_id: int, **values) -> None:
    async with app.state.db.session_factory() as session:
        async with session.begin():
            row = await session.get(VerificationToken, int(token_id))
            assert row is not None
            for key, value in values.items():
                setattr(row, key, value)
