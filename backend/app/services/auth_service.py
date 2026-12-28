"""登录、会话、CSRF、管理员 TOTP 与一次性恢复码的业务服务。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

import pyotp
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.user import User, UserDevice, UserSession
from app.schemas.common import ApiError
from app.security.csrf import (
    constant_time_equals,
    hash_token,
    issue_challenge_token,
    new_token,
    verify_challenge_payload,
    verify_challenge_token,
)
from app.security.passwords import (
    PasswordPolicyError,
    get_dummy_password_hash,
    hash_password,
    needs_rehash,
    validate_password,
    verify_password,
)
from app.security.rate_limit import RateLimiter
from app.security.totp import (
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_recovery_codes,
    match_recovery_code,
    recovery_code_hash,
)
from app.services.preferences_service import default_preference

if TYPE_CHECKING:
    from app.services.invite_service import InviteService
    from app.services.verification_service import VerificationService

UTC = timezone.utc
INVALID_CREDENTIALS_MESSAGE = "登录信息不正确，请重试或找回密码"
DEVICE_TYPES = {"ios_pwa", "android_pwa", "desktop_web", "mobile_web"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def normalize_email(value: str) -> str:
    return (value or "").strip().lower()


def ip_prefix(value: str | None) -> str | None:
    if not value:
        return None
    text = value.split("%", 1)[0]
    try:
        if ":" in text:
            hextets = [part for part in text.split(":") if part]
            return ":".join(hextets[:4]) + "::/64"
        parts = text.split(".")
        if len(parts) == 4:
            return ".".join(parts[:3]) + ".0/24"
    except Exception:  # noqa: BLE001
        return None
    return text[:64]


def user_agent_summary(value: str | None) -> str | None:
    if not value:
        return None
    return value.strip()[:240] or None


@dataclass(slots=True)
class SessionBundle:
    user: User
    device: UserDevice
    session: UserSession
    session_token: str
    csrf_token: str
    expires_at: datetime


@dataclass(slots=True)
class LoginOutcome:
    status: str
    user: User | None = None
    bundle: SessionBundle | None = None
    challenge_token: str | None = None
    challenge_expires_in: int | None = None


@dataclass(slots=True)
class AuthContext:
    user: User
    session: UserSession
    device: UserDevice | None = None


class AuthService:
    def __init__(
        self,
        *,
        settings,
        clock=utcnow,
        invite_service: "InviteService | None" = None,
        verification_service: "VerificationService | None" = None,
    ) -> None:
        self.settings = settings
        self.clock = clock
        self.invite_service = invite_service
        self.verification_service = verification_service

    # ── 会话 ───────────────────────────────────────────────────────────
    async def create_session_bundle(
        self,
        session: AsyncSession,
        user: User,
        *,
        keep_logged_in: bool,
        device_name: str | None,
        device_type: str,
        user_agent: str | None,
        ip_prefix_value: str | None,
        now: datetime | None = None,
    ) -> SessionBundle:
        moment = (now or self.clock()).astimezone(UTC)
        device_type_value = (device_type or "desktop_web").strip()
        if device_type_value not in DEVICE_TYPES:
            device_type_value = "desktop_web"
        name = (device_name or "").strip()[:120]
        if not name:
            name = (user_agent_summary(user_agent) or "未命名设备")[:120]
        device = UserDevice(
            user_id=int(user.id),
            device_name=name,
            device_type=device_type_value,
            user_agent_summary=user_agent_summary(user_agent),
            is_primary_push=False,
            allow_offline_cache=False,
            push_enabled=False,
            last_active_at=moment,
        )
        session.add(device)
        await session.flush()
        session_token = new_token(32)
        csrf_token = new_token(32)
        if keep_logged_in:
            expires_at = moment + timedelta(days=int(self.settings.session_keep_days))
        else:
            expires_at = moment + timedelta(hours=int(self.settings.session_short_hours))
        user_session = UserSession(
            user_id=int(user.id),
            device_id=int(device.id),
            session_token_hash=hash_token(session_token),
            csrf_token_hash=hash_token(csrf_token),
            keep_logged_in=bool(keep_logged_in),
            expires_at=expires_at,
            ip_prefix=ip_prefix_value,
            last_seen_at=moment,
            revoked_at=None,
        )
        session.add(user_session)
        await session.flush()
        return SessionBundle(
            user=user,
            device=device,
            session=user_session,
            session_token=session_token,
            csrf_token=csrf_token,
            expires_at=expires_at,
        )

    async def get_auth_context(
        self,
        session: AsyncSession,
        raw_token: str | None,
        *,
        now: datetime | None = None,
    ) -> AuthContext | None:
        if not raw_token:
            return None
        moment = (now or self.clock()).astimezone(UTC)
        user_session = (
            await session.execute(
                select(UserSession).where(
                    UserSession.session_token_hash == hash_token(raw_token)
                )
            )
        ).scalar_one_or_none()
        if user_session is None:
            return None
        if user_session.revoked_at is not None:
            return None
        if user_session.expires_at <= moment:
            return None
        user = await session.get(User, int(user_session.user_id))
        if user is None or user.status != "active":
            return None
        device = await session.get(UserDevice, int(user_session.device_id))
        if device is not None and device.revoked_at is not None:
            return None
        return AuthContext(user=user, session=user_session, device=device)

    async def rotate_session_csrf(
        self,
        session: AsyncSession,
        raw_token: str | None,
        *,
        now: datetime | None = None,
    ) -> tuple[User, UserSession, str] | None:
        if not raw_token:
            return None
        moment = (now or self.clock()).astimezone(UTC)
        user_session = (
            await session.execute(
                select(UserSession).where(
                    UserSession.session_token_hash == hash_token(raw_token)
                )
            )
        ).scalar_one_or_none()
        if (
            user_session is None
            or user_session.revoked_at is not None
            or user_session.expires_at <= moment
        ):
            return None
        user = await session.get(User, int(user_session.user_id))
        if user is None or user.status != "active":
            return None
        csrf_token = new_token(32)
        user_session.csrf_token_hash = hash_token(csrf_token)
        await session.flush()
        return user, user_session, csrf_token

    async def revoke_session(
        self, session: AsyncSession, auth: AuthContext, *, now: datetime | None = None
    ) -> None:
        auth.session.revoked_at = (now or self.clock()).astimezone(UTC)
        await session.flush()

    # ── 受邀注册与找回密码 ─────────────────────────────────────────────
    async def complete_registration(
        self,
        session: AsyncSession,
        *,
        invite_code: str,
        register_ticket: str,
        password: str,
        password_confirm: str,
        device_name: str | None,
        device_type: str,
        user_agent: str | None,
        ip_prefix_value: str | None,
        now: datetime | None = None,
    ) -> SessionBundle:
        if self.verification_service is None or self.invite_service is None:
            raise RuntimeError("registration_services_not_configured")
        moment = (now or self.clock()).astimezone(UTC)
        if password != password_confirm:
            raise ApiError(
                "PASSWORD_MISMATCH", "两次输入的密码不一致", status_code=400
            )
        ticket = await self.verification_service.require_valid_register_ticket(
            session, register_ticket, now=moment
        )
        email = ticket.target_email
        try:
            validate_password(password, email)
        except PasswordPolicyError as exc:
            raise ApiError(exc.code, exc.message, status_code=400) from None

        # 条件插入避免重复邮箱导致的整事务异常；与邀请条件消费共同保证失败不消耗邀请。
        user_id = await session.scalar(
            pg_insert(User)
            .values(
                email=email,
                email_verified_at=moment,
                password_hash=hash_password(password),
                role="member",
                status="active",
                onboarding_completed=False,
                created_at=moment,
                updated_at=moment,
            )
            .on_conflict_do_nothing(index_elements=[User.email])
            .returning(User.id)
        )
        if user_id is None:
            raise ApiError(
                "EMAIL_ALREADY_REGISTERED",
                "该邮箱暂时无法完成注册，请返回登录或使用找回密码",
                status_code=409,
            )
        user = await session.get(User, int(user_id))
        if user is None:
            raise ApiError("REGISTER_FAILED", "注册未完成，请稍后重试", status_code=500)
        session.add(default_preference(int(user.id)))
        redeemed = await self.invite_service.redeem(
            session, invite_code, user_id=int(user.id), now=moment
        )
        if not redeemed:
            raise ApiError(
                "INVITE_ALREADY_USED",
                "邀请码已被使用或已失效",
                status_code=409,
            )
        await self.verification_service.consume_register_ticket(
            session, ticket, now=moment
        )
        return await self.create_session_bundle(
            session,
            user,
            keep_logged_in=False,
            device_name=device_name,
            device_type=device_type,
            user_agent=user_agent,
            ip_prefix_value=ip_prefix_value,
            now=moment,
        )

    async def confirm_password_reset(
        self,
        session: AsyncSession,
        *,
        reset_token: str,
        new_password: str,
        new_password_confirm: str,
        now: datetime | None = None,
    ) -> dict:
        if self.verification_service is None:
            raise RuntimeError("verification_service_not_configured")
        moment = (now or self.clock()).astimezone(UTC)
        if new_password != new_password_confirm:
            raise ApiError(
                "PASSWORD_MISMATCH", "两次输入的密码不一致", status_code=400
            )
        token_row, user = await self.verification_service.require_valid_password_reset_token(
            session, token=reset_token, now=moment
        )
        try:
            validate_password(new_password, user.email)
        except PasswordPolicyError as exc:
            raise ApiError(exc.code, exc.message, status_code=400) from None
        await self.verification_service.consume_password_reset_token(
            session, token_row, now=moment
        )
        user.password_hash = hash_password(new_password)
        await session.execute(
            update(UserSession)
            .where(
                UserSession.user_id == int(user.id),
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=moment)
        )
        await session.execute(
            update(UserDevice)
            .where(UserDevice.user_id == int(user.id))
            .values(
                push_enabled=False,
                push_endpoint=None,
                push_p256dh=None,
                push_auth=None,
                is_primary_push=False,
            )
        )
        await session.flush()
        await self.verification_service.send_password_changed_notice(
            email=user.email, now=moment
        )
        return {
            "reset": True,
            "message": "密码已重置，请使用新密码重新登录",
        }

    # ── 登录 ───────────────────────────────────────────────────────────
    async def authenticate(
        self,
        session: AsyncSession,
        *,
        email: str,
        password: str,
        keep_logged_in: bool,
        device_name: str | None,
        device_type: str,
        user_agent: str | None,
        ip_value: str | None,
        limiter: RateLimiter,
        now: datetime | None = None,
    ) -> LoginOutcome:
        moment = (now or self.clock()).astimezone(UTC)
        email_norm = normalize_email(email)
        account_key = f"login:{email_norm}"
        ip_key = f"ip:{ip_value or 'unknown'}"
        retry = await limiter.retry_after(account_key, ip_key)
        if retry > 0:
            raise ApiError(
                "RATE_LIMITED",
                "尝试次数过多，请稍后再试",
                status_code=429,
                retry_after_sec=max(1, math.ceil(retry)),
            )
        user = (
            await session.execute(select(User).where(User.email == email_norm))
        ).scalar_one_or_none()
        if user is None:
            verify_password(get_dummy_password_hash(), password)
            await limiter.record_failure(account_key, ip_key)
            raise ApiError(
                "INVALID_CREDENTIALS", INVALID_CREDENTIALS_MESSAGE, status_code=401
            )
        if not verify_password(user.password_hash, password):
            await limiter.record_failure(account_key, ip_key)
            raise ApiError(
                "INVALID_CREDENTIALS", INVALID_CREDENTIALS_MESSAGE, status_code=401
            )
        if needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)
        if user.status != "active":
            raise ApiError(
                "ACCOUNT_SUSPENDED", "账号已停用，请联系管理员", status_code=403
            )
        await limiter.reset(account_key)
        if user.role == "admin":
            if user.totp_enabled_at is None:
                bundle = await self.create_session_bundle(
                    session,
                    user,
                    keep_logged_in=keep_logged_in,
                    device_name=device_name,
                    device_type=device_type,
                    user_agent=user_agent,
                    ip_prefix_value=ip_prefix(ip_value),
                    now=moment,
                )
                return LoginOutcome(
                    status="totp_setup_required", user=user, bundle=bundle
                )
            challenge_ttl = int(self.settings.totp_challenge_ttl_seconds)
            challenge = issue_challenge_token(
                self.settings,
                user_id=int(user.id),
                purpose="admin_totp",
                ttl_seconds=challenge_ttl,
                extra={"keep_logged_in": bool(keep_logged_in)},
                now=moment,
            )
            return LoginOutcome(
                status="totp_required",
                user=None,
                challenge_token=challenge,
                challenge_expires_in=challenge_ttl,
            )
        bundle = await self.create_session_bundle(
            session,
            user,
            keep_logged_in=keep_logged_in,
            device_name=device_name,
            device_type=device_type,
            user_agent=user_agent,
            ip_prefix_value=ip_prefix(ip_value),
            now=moment,
        )
        return LoginOutcome(status="authenticated", user=user, bundle=bundle)

    async def complete_totp_login(
        self,
        session: AsyncSession,
        *,
        challenge_token: str,
        code: str,
        device_name: str | None,
        device_type: str,
        user_agent: str | None,
        ip_value: str | None,
        limiter: RateLimiter,
        now: datetime | None = None,
    ) -> LoginOutcome:
        moment = (now or self.clock()).astimezone(UTC)
        payload = verify_challenge_payload(
            self.settings, challenge_token, purpose="admin_totp", now=moment
        )
        if payload is None:
            raise ApiError(
                "TOTP_CHALLENGE_INVALID",
                "二次验证已过期，请重新登录",
                status_code=401,
            )
        try:
            user_id = int(payload["user_id"])
        except (KeyError, TypeError, ValueError):
            raise ApiError(
                "TOTP_CHALLENGE_INVALID",
                "二次验证已过期，请重新登录",
                status_code=401,
            ) from None
        user = await session.get(User, user_id)
        if user is None or user.role != "admin" or user.totp_enabled_at is None:
            raise ApiError(
                "TOTP_CHALLENGE_INVALID",
                "二次验证已过期，请重新登录",
                status_code=401,
            )
        account_key = f"totp:{user.id}"
        ip_key = f"ip:{ip_value or 'unknown'}"
        retry = await limiter.retry_after(account_key, ip_key)
        if retry > 0:
            raise ApiError(
                "RATE_LIMITED",
                "尝试次数过多，请稍后再试",
                status_code=429,
                retry_after_sec=max(1, math.ceil(retry)),
            )
        if not self._verify_totp_or_recovery(user, code, moment):
            await limiter.record_failure(account_key, ip_key)
            raise ApiError("INVALID_TOTP", "验证码不正确或已失效", status_code=401)
        if user.status != "active":
            raise ApiError(
                "ACCOUNT_SUSPENDED", "账号已停用，请联系管理员", status_code=403
            )
        await limiter.reset(account_key)
        bundle = await self.create_session_bundle(
            session,
            user,
            keep_logged_in=bool(payload.get("keep_logged_in", False)),
            device_name=device_name,
            device_type=device_type,
            user_agent=user_agent,
            ip_prefix_value=ip_prefix(ip_value),
            now=moment,
        )
        return LoginOutcome(status="authenticated", user=user, bundle=bundle)

    # ── TOTP 与恢复码 ──────────────────────────────────────────────────
    @staticmethod
    def _ensure_admin(user: User) -> None:
        if user.role != "admin":
            raise ApiError("ADMIN_REQUIRED", "需要管理员权限", status_code=403)

    @staticmethod
    def _verify_current_password(user: User, current_password: str) -> None:
        if not verify_password(user.password_hash, current_password):
            raise ApiError(
                "CURRENT_PASSWORD_INVALID", "当前密码不正确", status_code=400
            )

    def _totp_code_valid(self, user: User, code: str) -> bool:
        secret = decrypt_totp_secret(self.settings, user.totp_secret_enc)
        if not secret:
            return False
        value = (code or "").strip()
        if len(value) == 6 and value.isdigit():
            return bool(pyotp.TOTP(secret).verify(value, valid_window=1))
        return False

    def _verify_totp_or_recovery(self, user: User, code: str, moment: datetime) -> bool:
        if self._totp_code_valid(user, code):
            return True
        if not match_recovery_code(code, user.recovery_codes_hash):
            return False
        candidate_hash = recovery_code_hash(code)
        remaining = [
            stored
            for stored in (user.recovery_codes_hash or [])
            if not constant_time_equals(stored, candidate_hash)
        ]
        user.recovery_codes_hash = remaining
        return True

    async def start_totp_setup(
        self,
        session: AsyncSession,
        user: User,
        *,
        current_password: str,
        now: datetime | None = None,
    ) -> tuple[str, str]:
        moment = (now or self.clock()).astimezone(UTC)
        self._ensure_admin(user)
        self._verify_current_password(user, current_password)
        if user.totp_enabled_at is not None:
            raise ApiError(
                "TOTP_ALREADY_ENABLED", "管理员二次验证已启用", status_code=409
            )
        secret = pyotp.random_base32()
        user.totp_secret_enc = encrypt_totp_secret(self.settings, secret)
        user.totp_enabled_at = None
        await session.flush()
        uri = pyotp.TOTP(secret).provisioning_uri(
            name=user.email, issuer_name=self.settings.app_name
        )
        return secret, uri

    async def confirm_totp(
        self,
        session: AsyncSession,
        user: User,
        *,
        totp_code: str,
        now: datetime | None = None,
    ) -> list[str]:
        moment = (now or self.clock()).astimezone(UTC)
        self._ensure_admin(user)
        if user.totp_enabled_at is not None:
            raise ApiError(
                "TOTP_ALREADY_ENABLED", "管理员二次验证已启用", status_code=409
            )
        if not user.totp_secret_enc or not decrypt_totp_secret(
            self.settings, user.totp_secret_enc
        ):
            raise ApiError(
                "TOTP_SETUP_REQUIRED", "请先发起验证器绑定", status_code=400
            )
        if not self._totp_code_valid(user, totp_code):
            raise ApiError("INVALID_TOTP", "验证码不正确", status_code=400)
        codes = generate_recovery_codes()
        user.recovery_codes_hash = [recovery_code_hash(code) for code in codes]
        user.totp_enabled_at = moment
        await session.flush()
        # 绑定完成前的受限会话不得继续使用；强制重新登录并完成 TOTP 校验。
        await session.execute(
            update(UserSession)
            .where(
                UserSession.user_id == user.id,
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=moment)
        )
        return codes

    async def regenerate_recovery_codes(
        self,
        session: AsyncSession,
        user: User,
        *,
        current_password: str,
        totp_code: str,
        now: datetime | None = None,
    ) -> list[str]:
        moment = (now or self.clock()).astimezone(UTC)
        self._ensure_admin(user)
        if user.totp_enabled_at is None:
            raise ApiError(
                "TOTP_SETUP_REQUIRED", "请先完成管理员二次验证绑定", status_code=403
            )
        self._verify_current_password(user, current_password)
        if not self._totp_code_valid(user, totp_code):
            raise ApiError("INVALID_TOTP", "验证码不正确", status_code=400)
        codes = generate_recovery_codes()
        user.recovery_codes_hash = [recovery_code_hash(code) for code in codes]
        await session.flush()
        return codes
