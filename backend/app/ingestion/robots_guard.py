"""RFC 9309 robots.txt 解析与缓存（protego），失败时默认拒绝。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from protego import Protego

from app.ingestion.safe_http import SafeHttpClient, SafeHttpError


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class RobotsPolicy:
    host: str
    fetched_at: datetime
    expires_at: datetime
    robots: Protego | None
    raw_text: str | None
    rules_hash: str | None
    status: str
    allow_all: bool
    reason: str


@dataclass(frozen=True, slots=True)
class RobotsChange:
    host: str
    old_hash: str | None
    new_hash: str | None
    old_status: str
    new_status: str
    changed_at: datetime


class RobotsGuard:
    def __init__(
        self,
        client: SafeHttpClient,
        *,
        cache_ttl_seconds: float = 24 * 3600,
        failure_backoff_seconds: float = 30 * 60,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.client = client
        self.cache_ttl_seconds = cache_ttl_seconds
        self.failure_backoff_seconds = failure_backoff_seconds
        self.clock = clock
        self._cache: dict[str, RobotsPolicy] = {}
        self._changes: dict[str, RobotsChange] = {}

    @staticmethod
    def _normalize_host(domain: str) -> str:
        host = domain.strip().lower().rstrip(".")
        # 允许直接传入 https://host/ 形式；提取 hostname。
        if "://" in host:
            from urllib.parse import urlsplit

            host = (urlsplit(host).hostname or "").rstrip(".").lower()
        return host

    def get_policy(self, domain: str) -> RobotsPolicy | None:
        return self._cache.get(self._normalize_host(domain))

    def last_change(self, domain: str) -> RobotsChange | None:
        return self._changes.get(self._normalize_host(domain))

    async def _fetch_policy(self, host: str, now: datetime) -> RobotsPolicy:
        robots_url = f"https://{host}/robots.txt"
        normal_expiry = now + timedelta(seconds=self.cache_ttl_seconds)
        failure_expiry = now + timedelta(seconds=self.failure_backoff_seconds)
        try:
            response = await self.client.safe_get(
                robots_url,
                allowed_domains=[host],
                allowed_paths=None,
                check_robots=False,
            )
        except SafeHttpError as exc:
            return RobotsPolicy(
                host=host,
                fetched_at=now,
                expires_at=failure_expiry,
                robots=None,
                raw_text=None,
                rules_hash=None,
                status="disallow_all",
                allow_all=False,
                reason=f"robots_fetch_error:{type(exc).__name__}",
            )

        status = response.status_code
        content_type = response.headers.get("content-type", "").lower()
        if status in {404, 410}:
            return RobotsPolicy(
                host=host,
                fetched_at=now,
                expires_at=normal_expiry,
                robots=None,
                raw_text=None,
                rules_hash=None,
                status="allow_all",
                allow_all=True,
                reason=f"robots_http_{status}",
            )
        if status != 200:
            # 401/403/429/5xx 等一律保守按“禁止全部”处理并进入退避。
            return RobotsPolicy(
                host=host,
                fetched_at=now,
                expires_at=failure_expiry,
                robots=None,
                raw_text=None,
                rules_hash=None,
                status="disallow_all",
                allow_all=False,
                reason=f"robots_http_{status}",
            )

        text = response.text
        stripped = text.lstrip("\ufeff \t\r\n").lower()
        if (
            "text/html" in content_type
            or stripped.startswith("<!doctype html")
            or stripped.startswith("<html")
        ):
            return RobotsPolicy(
                host=host,
                fetched_at=now,
                expires_at=normal_expiry,
                robots=None,
                raw_text=text,
                rules_hash=hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest(),
                status="disallow_all",
                allow_all=False,
                reason="robots_invalid_html",
            )
        try:
            robots = Protego.parse(text)
            rules_hash = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
        except Exception as exc:  # noqa: BLE001 - 解析失败按禁止全部处理
            return RobotsPolicy(
                host=host,
                fetched_at=now,
                expires_at=normal_expiry,
                robots=None,
                raw_text=text,
                rules_hash=hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest(),
                status="disallow_all",
                allow_all=False,
                reason=f"robots_parse_error:{type(exc).__name__}",
            )
        # 空 robots.txt 仍由 Protego 表现“无限制”；显式记录 allow_all 语义。
        if not stripped:
            return RobotsPolicy(
                host=host,
                fetched_at=now,
                expires_at=normal_expiry,
                robots=robots,
                raw_text=text,
                rules_hash=rules_hash,
                status="allow_all",
                allow_all=True,
                reason="robots_empty",
            )
        return RobotsPolicy(
            host=host,
            fetched_at=now,
            expires_at=normal_expiry,
            robots=robots,
            raw_text=text,
            rules_hash=rules_hash,
            status="parsed",
            allow_all=False,
            reason="robots_parsed",
        )

    async def _ensure_policy(self, host: str, now: datetime | None) -> RobotsPolicy:
        moment = now or self.clock()
        cached = self._cache.get(host)
        if cached is not None and moment < cached.expires_at:
            return cached
        policy = await self._fetch_policy(host, moment)
        previous = self._cache.get(host)
        if previous is not None and previous.rules_hash != policy.rules_hash:
            self._changes[host] = RobotsChange(
                host=host,
                old_hash=previous.rules_hash,
                new_hash=policy.rules_hash,
                old_status=previous.status,
                new_status=policy.status,
                changed_at=moment,
            )
        self._cache[host] = policy
        return policy

    async def can_fetch(
        self,
        domain: str,
        path: str,
        user_agent: str,
        *,
        now: datetime | None = None,
    ) -> bool:
        host = self._normalize_host(domain)
        if not host:
            return False
        policy = await self._ensure_policy(host, now)
        if policy.robots is None:
            return policy.allow_all
        target_path = path if path.startswith("/") else "/" + path
        return bool(policy.robots.can_fetch(f"https://{host}{target_path}", user_agent))

    async def crawl_delay(
        self,
        domain: str,
        user_agent: str,
        *,
        now: datetime | None = None,
    ) -> float | None:
        host = self._normalize_host(domain)
        if not host:
            return None
        policy = await self._ensure_policy(host, now)
        if policy.robots is None:
            return None
        try:
            delay = policy.robots.crawl_delay(user_agent)
        except Exception:  # noqa: BLE001
            return None
        return float(delay) if delay is not None else None
