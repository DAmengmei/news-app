"""注册验证码、注册票据与找回密码令牌服务。

所有 OTP、注册票据与重置令牌均只在响应/邮件中返回明文，数据库只保存 SHA-256。
开发/测试默认 capture 邮件；真实 SMTP 未启用。
"""

from __future__ import annotations

import math
import secrets
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.user import User, VerificationToken
from app.schemas.common import ApiError
from app.security.csrf import constant_time_equals, hash_token, new_token
from app.security.rate_limit import RateLimiter

UTC = timezone.utc
REGISTER_START_MESSAGE = "如果该邮箱可以完成注册，验证码将发送到该邮箱；如该邮箱已注册，你会收到登录指引。"
RESET_REQUEST_MESSAGE = "如该邮箱可用，你会收到重置邮件。"
OTP_INVALID_MESSAGE = "验证码不正确或已失效"
REGISTER_TICKET_INVALID_MESSAGE = "注册验证已过期或无效，请重新验证邮箱"
RESET_TOKEN_INVALID_MESSAGE = "重置链接无效或已失效，请重新申请"
REGISTER_OTP_PURPOSE = "register_otp"
REGISTER_TICKET_PURPOSE = "register_ticket"
PASSWORD_RESET_PURPOSE = "password_reset"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def normalize_email(value: str | None) -> str:
    return (value or "").strip().lower()


def _rate_limited(retry: float, message: str) -> ApiError:
    return ApiError(
        "RATE_LIMITED",
        message,
        status_code=429,
        retry_after_sec=max(1, math.ceil(retry)),
    )


class VerificationService:
    def __init__(
        self,
        *,
        settings,
        mail_service,
        invite_service,
        clock=utcnow,
        registration_limiter: RateLimiter | None = None,
        password_reset_limiter: RateLimiter | None = None,
    ) -> None:
        self.settings = settings
        self.mail_service = mail_service
        self.invite_service = invite_service
        self.clock = clock
        self.registration_limiter = registration_limiter or RateLimiter(
            max_account_failures=int(settings.registration_start_email_limit),
            max_ip_failures=int(settings.registration_start_ip_limit),
            window_seconds=float(settings.registration_start_window_seconds),
            clock=time.monotonic,
        )
        self.password_reset_limiter = password_reset_limiter or RateLimiter(
            max_account_failures=int(settings.password_reset_email_limit),
            max_ip_failures=int(settings.password_reset_ip_limit),
            window_seconds=float(settings.password_reset_window_seconds),
            clock=time.monotonic,
        )

    @staticmethod
    async def _lock_email(session: AsyncSession, scope: str, email: str) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"jw:{scope}:{email}"},
        )

    def _registration_otp_body(self, code: str) -> str:
        return "\n".join(
            [
                "你好，",
                "",
                f"你正在注册今日经纬。本次 6 位注册验证码：{code}",
                "验证码 10 分钟内有效，60 秒后可重新发送；新验证码会使旧验证码失效。",
                "请勿把验证码或本邮件转发给他人。如非本人操作，请忽略本邮件。",
                "",
                "今日经纬",
            ]
        )

    def _login_guidance_body(self) -> str:
        login_url = f"{self.settings.app_origin.rstrip('/')}/login"
        return "\n".join(
            [
                "你好，",
                "",
                "你正在使用本邮箱尝试注册今日经纬，但该邮箱已经注册。",
                "请直接登录；如忘记密码，可使用登录页的“找回密码”功能。",
                f"登录地址：{login_url}",
                "如非本人操作，请忽略本邮件，不要向他人转发登录指引。",
                "",
                "今日经纬",
            ]
        )

    def _password_reset_body(self, token: str) -> str:
        link = (
            f"{self.settings.app_origin.rstrip('/')}/reset-password?token={token}"
        )
        return "\n".join(
            [
                "你好，",
                "",
                "我们收到重置今日经纬账号密码的申请。请在 15 分钟内打开以下链接设置新密码：",
                link,
                "",
                "该链接只能使用一次；再次申请会立即替换旧链接。",
                "如非本人操作，请忽略本邮件，你的原密码仍然有效。",
                "",
                "今日经纬",
            ]
        )

    def _password_changed_body(self, moment: datetime) -> str:
        login_url = f"{self.settings.app_origin.rstrip('/')}/login"
        timestamp = moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
        return "\n".join(
            [
                "你好，",
                "",
                f"你的今日经纬账号密码已于 {timestamp} 重置。",
                "全部旧会话与推送绑定已撤销。请使用新密码重新登录，并重新确认通知设备。",
                f"登录地址：{login_url}",
                "如非本人操作，请立即联系管理员。",
                "",
                "今日经纬",
            ]
        )

    async def register_start(
        self,
        session: AsyncSession,
        *,
        invite_code: str,
        email: str,
        accepted_terms: bool,
        ip_value: str | None,
        now: datetime | None = None,
    ) -> dict:
        moment = (now or self.clock()).astimezone(UTC)
        normalized = normalize_email(email)
        invite = await self.invite_service.get_available(
            session, invite_code, now=moment
        )
        if invite is None:
            raise ApiError(
                "INVITE_UNAVAILABLE",
                "邀请码不可用，请联系邀请人",
                status_code=400,
            )
        if accepted_terms is not True:
            raise ApiError(
                "TERMS_REQUIRED",
                "请阅读并同意服务条款与隐私说明",
                status_code=400,
            )

        account_key = f"email:{normalized}"
        ip_key = f"ip:{ip_value or 'unknown'}"
        retry = await self.registration_limiter.retry_after(account_key, ip_key)
        if retry > 0:
            raise _rate_limited(retry, "请求过于频繁，请稍后再试")
        await self.registration_limiter.record_failure(account_key, ip_key)

        await self._lock_email(session, "register", normalized)
        cooldown = int(self.settings.registration_otp_resend_cooldown_seconds)
        latest = await session.scalar(
            select(VerificationToken)
            .where(
                VerificationToken.purpose == REGISTER_OTP_PURPOSE,
                VerificationToken.target_email == normalized,
            )
            .order_by(
                VerificationToken.created_at.desc(), VerificationToken.id.desc()
            )
            .limit(1)
        )
        if latest is not None:
            ready_at = latest.created_at + timedelta(seconds=cooldown)
            if ready_at > moment:
                raise _rate_limited(
                    (ready_at - moment).total_seconds(),
                    "验证码发送过于频繁，请稍后再试",
                )

        await session.execute(
            update(VerificationToken)
            .where(
                VerificationToken.purpose == REGISTER_OTP_PURPOSE,
                VerificationToken.target_email == normalized,
                VerificationToken.consumed_at.is_(None),
                VerificationToken.invalidated_at.is_(None),
            )
            .values(invalidated_at=moment)
        )
        code = f"{secrets.randbelow(1_000_000):06d}"
        otp_ttl = int(self.settings.registration_otp_ttl_seconds)
        otp = VerificationToken(
            purpose=REGISTER_OTP_PURPOSE,
            target_email=normalized,
            user_id=None,
            token_hash=hash_token(code),
            expires_at=moment + timedelta(seconds=otp_ttl),
            failed_attempts=0,
            created_at=moment,
        )
        session.add(otp)
        await session.flush()

        existing_user = await session.scalar(
            select(User).where(User.email == normalized)
        )
        if existing_user is None:
            await self.mail_service.send(
                to=normalized,
                subject="今日经纬 · 注册验证码",
                body=self._registration_otp_body(code),
                category="email_otp",
                ref_id=f"register_otp:{otp.id}",
            )
        else:
            # 对已注册邮箱不发放可用 OTP，但保留同形响应与冷却记录防枚举。
            otp.invalidated_at = moment
            await session.flush()
            await self.mail_service.send(
                to=normalized,
                subject="今日经纬 · 登录指引",
                body=self._login_guidance_body(),
                category="email_security",
                ref_id=f"register_guidance:{otp.id}",
            )
        return {
            "message": REGISTER_START_MESSAGE,
            "expires_in_sec": otp_ttl,
            "resend_cooldown_sec": cooldown,
        }

    async def register_verify(
        self,
        session: AsyncSession,
        *,
        email: str,
        otp_code: str,
        now: datetime | None = None,
    ) -> dict:
        moment = (now or self.clock()).astimezone(UTC)
        normalized = normalize_email(email)
        token = await session.scalar(
            select(VerificationToken)
            .where(
                VerificationToken.purpose == REGISTER_OTP_PURPOSE,
                VerificationToken.target_email == normalized,
            )
            .order_by(
                VerificationToken.created_at.desc(), VerificationToken.id.desc()
            )
            .limit(1)
            .with_for_update()
        )
        if (
            token is None
            or token.consumed_at is not None
            or token.invalidated_at is not None
            or token.expires_at <= moment
        ):
            raise ApiError("OTP_INVALID", OTP_INVALID_MESSAGE, status_code=400)
        if not constant_time_equals(hash_token(otp_code.strip()), token.token_hash):
            token.failed_attempts = int(token.failed_attempts or 0) + 1
            max_attempts = int(self.settings.registration_otp_max_attempts)
            if token.failed_attempts >= max_attempts:
                token.invalidated_at = moment
                message = "验证码错误次数过多，请重新发送验证码"
            else:
                message = "验证码不正确，请重试"
            await session.flush()
            raise ApiError("OTP_INVALID", message, status_code=400)

        token.consumed_at = moment
        await session.execute(
            update(VerificationToken)
            .where(
                VerificationToken.purpose == REGISTER_OTP_PURPOSE,
                VerificationToken.target_email == normalized,
                VerificationToken.id != token.id,
                VerificationToken.consumed_at.is_(None),
                VerificationToken.invalidated_at.is_(None),
            )
            .values(invalidated_at=moment)
        )
        await session.execute(
            update(VerificationToken)
            .where(
                VerificationToken.purpose == REGISTER_TICKET_PURPOSE,
                VerificationToken.target_email == normalized,
                VerificationToken.consumed_at.is_(None),
                VerificationToken.invalidated_at.is_(None),
            )
            .values(invalidated_at=moment)
        )
        ticket = new_token(32)
        ticket_ttl = int(self.settings.register_ticket_ttl_seconds)
        session.add(
            VerificationToken(
                purpose=REGISTER_TICKET_PURPOSE,
                target_email=normalized,
                user_id=None,
                token_hash=hash_token(ticket),
                expires_at=moment + timedelta(seconds=ticket_ttl),
                failed_attempts=0,
                created_at=moment,
            )
        )
        await session.flush()
        return {
            "register_ticket": ticket,
            "expires_in_sec": ticket_ttl,
            "email": normalized,
        }

    async def require_valid_register_ticket(
        self,
        session: AsyncSession,
        token: str | None,
        *,
        now: datetime | None = None,
    ) -> VerificationToken:
        moment = (now or self.clock()).astimezone(UTC)
        if not token:
            raise ApiError(
                "REGISTER_TICKET_INVALID",
                REGISTER_TICKET_INVALID_MESSAGE,
                status_code=400,
            )
        row = await session.scalar(
            select(VerificationToken)
            .where(
                VerificationToken.purpose == REGISTER_TICKET_PURPOSE,
                VerificationToken.token_hash == hash_token(token),
            )
            .with_for_update()
        )
        if (
            row is None
            or row.consumed_at is not None
            or row.invalidated_at is not None
            or row.expires_at <= moment
        ):
            raise ApiError(
                "REGISTER_TICKET_INVALID",
                REGISTER_TICKET_INVALID_MESSAGE,
                status_code=400,
            )
        return row

    async def consume_register_ticket(
        self,
        session: AsyncSession,
        ticket: VerificationToken,
        *,
        now: datetime | None = None,
    ) -> None:
        moment = (now or self.clock()).astimezone(UTC)
        ticket.consumed_at = moment
        await session.flush()

    async def request_password_reset(
        self,
        session: AsyncSession,
        *,
        email: str,
        ip_value: str | None,
        now: datetime | None = None,
    ) -> dict:
        moment = (now or self.clock()).astimezone(UTC)
        normalized = normalize_email(email)
        account_key = f"email:{normalized}"
        ip_key = f"ip:{ip_value or 'unknown'}"
        retry = await self.password_reset_limiter.retry_after(account_key, ip_key)
        if retry > 0:
            raise _rate_limited(retry, "请求过于频繁，请稍后再试")
        await self.password_reset_limiter.record_failure(account_key, ip_key)

        await self._lock_email(session, "password_reset", normalized)
        user = await session.scalar(select(User).where(User.email == normalized))
        if user is not None:
            await session.execute(
                update(VerificationToken)
                .where(
                    VerificationToken.purpose == PASSWORD_RESET_PURPOSE,
                    VerificationToken.target_email == normalized,
                    VerificationToken.consumed_at.is_(None),
                    VerificationToken.invalidated_at.is_(None),
                )
                .values(invalidated_at=moment)
            )
            if user.status == "active":
                token = new_token(32)
                token_ttl = int(self.settings.password_reset_token_ttl_seconds)
                row = VerificationToken(
                    purpose=PASSWORD_RESET_PURPOSE,
                    target_email=normalized,
                    user_id=int(user.id),
                    token_hash=hash_token(token),
                    expires_at=moment + timedelta(seconds=token_ttl),
                    failed_attempts=0,
                    created_at=moment,
                )
                session.add(row)
                await session.flush()
                await self.mail_service.send(
                    to=normalized,
                    subject="今日经纬 · 重置密码",
                    body=self._password_reset_body(token),
                    category="email_security",
                    ref_id=f"password_reset:{row.id}",
                )
        return {"message": RESET_REQUEST_MESSAGE}

    async def verify_password_reset_token(
        self,
        session: AsyncSession,
        *,
        token: str | None,
        now: datetime | None = None,
    ) -> dict:
        moment = (now or self.clock()).astimezone(UTC)
        row = None
        if token:
            row = await session.scalar(
                select(VerificationToken).where(
                    VerificationToken.purpose == PASSWORD_RESET_PURPOSE,
                    VerificationToken.token_hash == hash_token(token),
                )
            )
        if row is None:
            return {"valid": False, "state": "invalid", "expires_in_sec": 0}
        if row.consumed_at is not None:
            return {"valid": False, "state": "used", "expires_in_sec": 0}
        if row.invalidated_at is not None:
            return {"valid": False, "state": "replaced", "expires_in_sec": 0}
        if row.expires_at <= moment:
            return {"valid": False, "state": "expired", "expires_in_sec": 0}
        user = await session.get(User, int(row.user_id)) if row.user_id else None
        if user is None or user.status != "active":
            return {"valid": False, "state": "invalid", "expires_in_sec": 0}
        remaining = max(1, math.ceil((row.expires_at - moment).total_seconds()))
        return {"valid": True, "state": "valid", "expires_in_sec": remaining}

    async def require_valid_password_reset_token(
        self,
        session: AsyncSession,
        *,
        token: str,
        now: datetime | None = None,
    ) -> tuple[VerificationToken, User]:
        moment = (now or self.clock()).astimezone(UTC)
        row = await session.scalar(
            select(VerificationToken)
            .where(
                VerificationToken.purpose == PASSWORD_RESET_PURPOSE,
                VerificationToken.token_hash == hash_token(token),
            )
            .with_for_update()
        )
        if (
            row is None
            or row.consumed_at is not None
            or row.invalidated_at is not None
            or row.expires_at <= moment
            or row.user_id is None
        ):
            raise ApiError(
                "RESET_TOKEN_INVALID", RESET_TOKEN_INVALID_MESSAGE, status_code=400
            )
        user = await session.get(User, int(row.user_id))
        if user is None or user.status != "active":
            raise ApiError(
                "RESET_TOKEN_INVALID", RESET_TOKEN_INVALID_MESSAGE, status_code=400
            )
        return row, user

    async def consume_password_reset_token(
        self,
        session: AsyncSession,
        row: VerificationToken,
        *,
        now: datetime | None = None,
    ) -> None:
        moment = (now or self.clock()).astimezone(UTC)
        row.consumed_at = moment
        await session.execute(
            update(VerificationToken)
            .where(
                VerificationToken.purpose == PASSWORD_RESET_PURPOSE,
                VerificationToken.target_email == row.target_email,
                VerificationToken.id != row.id,
                VerificationToken.consumed_at.is_(None),
                VerificationToken.invalidated_at.is_(None),
            )
            .values(invalidated_at=moment)
        )
        await session.flush()

    async def send_password_changed_notice(
        self,
        *,
        email: str,
        now: datetime | None = None,
    ) -> None:
        moment = (now or self.clock()).astimezone(UTC)
        await self.mail_service.send(
            to=normalize_email(email),
            subject="今日经纬 · 密码已重置",
            body=self._password_changed_body(moment),
            category="email_security",
            ref_id=f"password_changed:{int(moment.timestamp())}",
        )
