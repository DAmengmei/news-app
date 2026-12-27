"""robots.txt（RFC 9309）解析、缓存、失败策略与抓取前拦截测试。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.ingestion.robots_guard import RobotsGuard
from app.ingestion.safe_http import (
    RobotsDisallowedError,
    SafeHttpClient,
)


async def _public_resolver(host: str) -> list[str]:
    return ["93.184.216.34"]


class RobotsFixture:
    def __init__(self, body: str, *, status: int = 200, content_type: str = "text/plain") -> None:
        self.body = body
        self.status = status
        self.content_type = content_type
        self.robots_requests = 0
        self.target_requests: list[str] = []
        self.inner = httpx.AsyncClient(
            transport=httpx.MockTransport(self._handle),
            follow_redirects=False,
        )
        self.http = SafeHttpClient(client=self.inner, resolver=_public_resolver)
        self.now = datetime(2026, 12, 27, 10, 0, tzinfo=timezone.utc)
        self.guard = RobotsGuard(
            self.http,
            cache_ttl_seconds=3600,
            failure_backoff_seconds=600,
            clock=lambda: self.now,
        )

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            self.robots_requests += 1
            return httpx.Response(
                self.status,
                text=self.body,
                headers={"content-type": self.content_type},
            )
        self.target_requests.append(str(request.url))
        return httpx.Response(200, text="synthetic target")

    async def aclose(self) -> None:
        await self.inner.aclose()


async def test_allow_disallow_longest_match_crawl_delay_and_cache() -> None:
    fixture = RobotsFixture(
        "User-agent: *\n"
        "Disallow: /private/\n"
        "Allow: /private/public/\n"
        "Crawl-delay: 2\n"
    )
    try:
        assert await fixture.guard.can_fetch(
            "allowed.test", "/public/page", "TodayMeridian/0.1"
        )
        assert not await fixture.guard.can_fetch(
            "allowed.test", "/private/secret", "TodayMeridian/0.1"
        )
        assert await fixture.guard.can_fetch(
            "allowed.test", "/private/public/page", "TodayMeridian/0.1"
        )
        assert fixture.robots_requests == 1
        assert await fixture.guard.crawl_delay("allowed.test", "TodayMeridian/0.1") == 2.0
    finally:
        await fixture.aclose()


async def test_404_allows_all_while_5xx_fails_closed() -> None:
    allow_fixture = RobotsFixture("not found", status=404)
    deny_fixture = RobotsFixture("server error", status=503)
    try:
        assert await allow_fixture.guard.can_fetch(
            "allowed.test", "/anything", "TodayMeridian/0.1"
        )
        assert not await deny_fixture.guard.can_fetch(
            "allowed.test", "/anything", "TodayMeridian/0.1"
        )
        assert allow_fixture.robots_requests == 1
        assert deny_fixture.robots_requests == 1
    finally:
        await allow_fixture.aclose()
        await deny_fixture.aclose()


async def test_html_robots_response_is_treated_as_disallow_all() -> None:
    fixture = RobotsFixture(
        "<!doctype html><html><body>not robots</body></html>",
        status=200,
        content_type="text/html",
    )
    try:
        assert not await fixture.guard.can_fetch(
            "allowed.test", "/anything", "TodayMeridian/0.1"
        )
        assert fixture.guard.get_policy("allowed.test").reason == "robots_invalid_html"
    finally:
        await fixture.aclose()


async def test_cache_expiry_refetches_and_detects_policy_change() -> None:
    fixture = RobotsFixture("User-agent: *\nAllow: /\n")
    try:
        assert await fixture.guard.can_fetch(
            "allowed.test", "/page", "TodayMeridian/0.1"
        )
        assert fixture.robots_requests == 1
        fixture.now += timedelta(minutes=30)
        assert await fixture.guard.can_fetch(
            "allowed.test", "/page", "TodayMeridian/0.1"
        )
        assert fixture.robots_requests == 1
        fixture.now += timedelta(hours=1)
        fixture.body = "User-agent: *\nDisallow: /page\n"
        assert not await fixture.guard.can_fetch(
            "allowed.test", "/page", "TodayMeridian/0.1"
        )
        assert fixture.robots_requests == 2
        change = fixture.guard.last_change("allowed.test")
        assert change is not None
        assert change.old_hash != change.new_hash
    finally:
        await fixture.aclose()


async def test_disallowed_robots_path_blocks_target_request() -> None:
    fixture = RobotsFixture("User-agent: *\nDisallow: /private/\n")
    try:
        with pytest.raises(RobotsDisallowedError):
            await fixture.http.safe_get(
                "https://allowed.test/private/page",
                ["allowed.test"],
                robots_guard=fixture.guard,
            )
        assert fixture.target_requests == []
        assert fixture.robots_requests == 1
        response = await fixture.http.safe_get(
            "https://allowed.test/public/page",
            ["allowed.test"],
            robots_guard=fixture.guard,
        )
        assert response.status_code == 200
        assert fixture.target_requests == ["https://allowed.test/public/page"]
        assert fixture.robots_requests == 1
    finally:
        await fixture.aclose()
