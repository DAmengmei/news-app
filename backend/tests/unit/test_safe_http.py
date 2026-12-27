"""SSRF 与重定向防护单测：全部使用注入 resolver 与 httpx.MockTransport，不访问真实网络。"""

from __future__ import annotations

import httpx
import pytest

from app.ingestion.safe_http import (
    BlockedRedirectError,
    BlockedRequestError,
    SafeHttpClient,
    ResponseTooLargeError,
    is_public_ip,
)


async def _public_resolver(host: str) -> list[str]:
    return ["93.184.216.34"]


async def _private_resolver(host: str) -> list[str]:
    return ["10.0.0.9"]


async def _mixed_resolver(host: str) -> list[str]:
    return ["93.184.216.34"] if host == "allowed.test" else ["10.0.0.9"]


def _build(handler, *, resolver=_public_resolver, **client_kwargs):
    requests: list[str] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return handler(request)

    inner = httpx.AsyncClient(
        transport=httpx.MockTransport(wrapped),
        follow_redirects=False,
    )
    return SafeHttpClient(client=inner, resolver=resolver, **client_kwargs), requests, inner


def test_ip_classification_blocks_private_and_reserved_ranges() -> None:
    assert is_public_ip("93.184.216.34") is True
    for address in (
        "127.0.0.1",
        "10.0.0.5",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "0.0.0.0",
        "224.0.0.1",
        "::1",
        "fc00::1",
        "fe80::1",
    ):
        assert is_public_ip(address) is False, address


async def test_public_allowed_domain_and_path_succeeds() -> None:
    client, requests, inner = _build(
        lambda request: httpx.Response(
            200,
            text="synthetic feed",
            headers={"content-type": "text/plain; charset=utf-8"},
        )
    )
    try:
        response = await client.safe_get(
            "https://allowed.test/feed.xml",
            ["allowed.test"],
            allowed_paths=["/feed.xml"],
        )
    finally:
        await inner.aclose()
    assert response.status_code == 200
    assert response.text == "synthetic feed"
    assert requests == ["https://allowed.test/feed.xml"]


@pytest.mark.parametrize(
    ("url", "domains", "paths"),
    [
        ("https://evil.test/feed.xml", ["allowed.test"], ["/feed.xml"]),
        ("https://allowed.test/secret", ["allowed.test"], ["/feed.xml"]),
        ("https://allowed.test/feed.xml/../secret", ["allowed.test"], ["/feed.xml"]),
        ("ftp://allowed.test/feed.xml", ["allowed.test"], ["/feed.xml"]),
        ("https://user:pass@allowed.test/feed.xml", ["allowed.test"], ["/feed.xml"]),
        ("https://allowed.test:0/feed.xml", ["allowed.test"], ["/feed.xml"]),
    ],
)
async def test_bad_scheme_domain_path_credentials_blocked_without_request(
    url: str, domains: list[str], paths: list[str]
) -> None:
    client, requests, inner = _build(
        lambda request: httpx.Response(200, text="must not be requested")
    )
    try:
        with pytest.raises(BlockedRequestError):
            await client.safe_get(url, domains, allowed_paths=paths)
    finally:
        await inner.aclose()
    assert requests == []


@pytest.mark.parametrize(
    ("url", "allowed_domains"),
    [
        ("https://127.0.0.1/feed.xml", ["127.0.0.1"]),
        ("https://10.0.0.5/feed.xml", ["10.0.0.5"]),
        ("https://169.254.169.254/latest/meta-data/", ["169.254.169.254"]),
        ("https://[::1]/feed.xml", ["::1"]),
    ],
)
async def test_private_loopback_and_metadata_literal_ips_blocked(
    url: str, allowed_domains: list[str]
) -> None:
    client, requests, inner = _build(
        lambda request: httpx.Response(200, text="must not be requested")
    )
    try:
        with pytest.raises(BlockedRequestError):
            await client.safe_get(url, allowed_domains)
    finally:
        await inner.aclose()
    assert requests == []


async def test_domain_resolving_to_private_ip_is_blocked_without_request() -> None:
    client, requests, inner = _build(
        lambda request: httpx.Response(200, text="must not be requested"),
        resolver=_private_resolver,
    )
    try:
        with pytest.raises(BlockedRequestError):
            await client.safe_get("https://internal.test/feed.xml", ["internal.test"])
    finally:
        await inner.aclose()
    assert requests == []


async def test_redirect_to_disallowed_domain_blocks_target_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "https://evil.test/secret"})
        return httpx.Response(200, text="target must not be requested")

    client, requests, inner = _build(handler)
    try:
        with pytest.raises(BlockedRedirectError):
            await client.safe_get("https://allowed.test/start", ["allowed.test"])
    finally:
        await inner.aclose()
    assert requests == ["https://allowed.test/start"]


async def test_redirect_to_host_with_private_dns_is_blocked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/start":
            return httpx.Response(
                302, headers={"location": "https://internal.test/secret"}
            )
        return httpx.Response(200, text="target must not be requested")

    client, requests, inner = _build(handler, resolver=_mixed_resolver)
    try:
        with pytest.raises(BlockedRedirectError):
            await client.safe_get(
                "https://allowed.test/start",
                ["allowed.test", "internal.test"],
            )
    finally:
        await inner.aclose()
    assert requests == ["https://allowed.test/start"]


async def test_redirect_chain_within_allowed_domain_follows_and_respects_limit() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/a":
            return httpx.Response(302, headers={"location": "/b"})
        if request.url.path == "/b":
            return httpx.Response(302, headers={"location": "https://allowed.test/c"})
        return httpx.Response(200, text="final")

    client, requests, inner = _build(handler)
    try:
        response = await client.safe_get("https://allowed.test/a", ["allowed.test"])
    finally:
        await inner.aclose()
    assert response.status_code == 200
    assert response.text == "final"
    assert response.redirect_chain == (
        "https://allowed.test/a",
        "https://allowed.test/b",
    )
    assert requests == [
        "https://allowed.test/a",
        "https://allowed.test/b",
        "https://allowed.test/c",
    ]

    client, requests, inner = _build(handler)
    try:
        with pytest.raises(BlockedRedirectError):
            await client.safe_get(
                "https://allowed.test/a",
                ["allowed.test"],
                max_redirects=1,
            )
    finally:
        await inner.aclose()
    assert requests == [
        "https://allowed.test/a",
        "https://allowed.test/b",
    ]


async def test_response_body_size_limit_is_enforced() -> None:
    client, requests, inner = _build(
        lambda request: httpx.Response(200, content=b"x" * 101)
    )
    try:
        with pytest.raises(ResponseTooLargeError):
            await client.safe_get(
                "https://allowed.test/feed.xml",
                ["allowed.test"],
                max_bytes=100,
            )
    finally:
        await inner.aclose()
    assert len(requests) == 1


async def _desktop_proxy_resolver(host: str) -> list[str]:
    return ["198.18.2.117", "2001:2::25b"]


async def test_desktop_egress_proxy_requires_explicit_opt_in_and_listed_domain() -> None:
    handler = lambda request: httpx.Response(200, text="ok")
    # 默认严格策略：特殊地址段与非公网地址一律拒绝，且不发出请求。
    default_client, default_requests, default_inner = _build(
        handler, resolver=_desktop_proxy_resolver
    )
    try:
        with pytest.raises(BlockedRequestError):
            await default_client.safe_get("https://allowed.test/feed.xml", ["allowed.test"])
    finally:
        await default_inner.aclose()
    assert default_requests == []

    # 显式 opt-in 且域名在批准列表时才放行 Docker Desktop 出口代理地址段。
    opted_client, opted_requests, opted_inner = _build(
        handler,
        resolver=_desktop_proxy_resolver,
        allow_desktop_egress_proxy=True,
        egress_proxy_allowed_domains=["allowed.test"],
    )
    try:
        response = await opted_client.safe_get(
            "https://allowed.test/feed.xml", ["allowed.test"]
        )
        assert response.status_code == 200
        with pytest.raises(BlockedRequestError):
            await opted_client.safe_get("https://other.test/feed.xml", ["other.test"])
    finally:
        await opted_inner.aclose()
    assert opted_requests == ["https://allowed.test/feed.xml"]

    # 即使 opt-in，也不能放行私网地址或未列出的域名。
    private_client, private_requests, private_inner = _build(
        handler,
        resolver=_private_resolver,
        allow_desktop_egress_proxy=True,
        egress_proxy_allowed_domains=["allowed.test"],
    )
    try:
        with pytest.raises(BlockedRequestError):
            await private_client.safe_get("https://allowed.test/feed.xml", ["allowed.test"])
    finally:
        await private_inner.aclose()
    assert private_requests == []
