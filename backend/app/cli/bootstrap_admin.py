"""受限的首位管理员初始化命令。

仅在系统中没有任何管理员时允许创建；密码必须来自环境变量
``JW_BOOTSTRAP_ADMIN_PASSWORD`` 或交互输入，不写入日志/输出。
管理员首次登录后必须完成 TOTP 绑定与一次性恢复码保存，才能访问管理接口。
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import re
import sys
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import get_settings
from app.db.models.user import User
from app.security.passwords import PasswordPolicyError, hash_password, validate_password

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class BootstrapError(RuntimeError):
    """管理员初始化被拒绝。"""


async def create_first_admin(
    session_factory: async_sessionmaker,
    *,
    email: str,
    password: str,
    now: datetime | None = None,
) -> User:
    email_norm = (email or "").strip().lower()
    if not EMAIL_RE.match(email_norm):
        raise BootstrapError("invalid_email")
    try:
        validate_password(password, email_norm)
    except PasswordPolicyError as exc:
        raise BootstrapError(exc.code) from exc
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    async with session_factory() as session:
        async with session.begin():
            # 串行化初始化命令，避免两个命令同时创建管理员。
            from sqlalchemy import text

            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('jw:bootstrap_admin'))")
            )
            admin_count = await session.scalar(
                select(func.count()).select_from(User).where(User.role == "admin")
            )
            if int(admin_count or 0) > 0:
                raise BootstrapError("admin_already_exists")
            existing = await session.scalar(
                select(User.id).where(User.email == email_norm)
            )
            if existing is not None:
                raise BootstrapError("email_already_registered")
            user = User(
                email=email_norm,
                email_verified_at=moment,
                password_hash=hash_password(password),
                role="admin",
                status="active",
                onboarding_completed=True,
            )
            session.add(user)
            await session.flush()
            return user


def _read_password() -> str:
    from_env = os.environ.get("JW_BOOTSTRAP_ADMIN_PASSWORD")
    if from_env:
        return from_env
    if not sys.stdin.isatty():
        raise BootstrapError("password_environment_variable_required")
    first = getpass.getpass("管理员密码（15～128 字符）：")
    second = getpass.getpass("再次输入管理员密码：")
    if first != second:
        raise BootstrapError("password_mismatch")
    return first


async def _run(email: str, password: str) -> dict:
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        user = await create_first_admin(
            session_factory, email=email, password=password
        )
        return {"created": True, "email": user.email, "role": user.role}
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="创建唯一首位管理员（仅无管理员时允许）")
    parser.add_argument("--email", required=True, help="首位管理员邮箱")
    args = parser.parse_args(argv)
    try:
        password = _read_password()
        result = asyncio.run(_run(args.email, password))
    except BootstrapError as exc:
        print(
            json.dumps({"created": False, "error": str(exc)}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 2
    except Exception as exc:  # noqa: BLE001 - 不输出敏感异常细节
        print(
            json.dumps(
                {"created": False, "error": f"bootstrap_failed:{type(exc).__name__}"},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
