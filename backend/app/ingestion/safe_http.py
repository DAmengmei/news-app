"""SSRF 防护异步 HTTP 客户端：域名/路径白名单、逐跳 DNS/IP 校验与重定向复验。"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import posixpath
import re
import socket
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urljoin, urlsplit

import httpx

if TYPE_CHECKING:
    from app.ingestion.robots_guard import RobotsGuard

DEFAULT_USER_AGENT = "TodayMeridian/0.1"
MAX_REDIRECTS = 3
DEFAULT_TIMEOUT_SECONDS = 15.0
DEFAULT_MAX_BYTES = 5 * 1024 * 1024
REDIRECT_STATUSES = {301, 302, 303, 307, 308}
# Docker Desktop 在部分 Windows 开发环境中把外部域名解析到其本地出口代理地址。
# 这两个地址段仅在显式 opt-in 的开发联调模式下、且仅对明确列出的域名放行。
PILOT_EGRESS_PROXY_NETWORKS = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("2001:2::/48"),
)

Resolver = Callable[[str], Awaitable[Sequence[str]]]


class SafeHttpError(RuntimeError):
    def __init__(self, message: str, *, url: str | None = None) -> None:
        super().__init__(message)
        self.url = url


class BlockedRequestError(SafeHttpError):
    """URL、域名、路径或 IP 未通过安全校验（请求未发出）。"""


class BlockedRedirectError(BlockedRequestError):
    """重定向链中某一跳未通过安全校验（目标请求未发出）。"""


class RobotsDisallowedError(SafeHttpError):
    """robots.txt 禁止抓取该路径（请求未发出）。"""


class ResponseTooLargeError(SafeHttpError):
    """响应体超过上限。"""


@dataclass(frozen=True, slots=True)
class HttpResponse:
    url: str
    status_code: int
    headers: dict[str, str]
    content: bytes
    elapsed_ms: int
    redirect_chain: tuple[str, ...] = ()
    encoding: str | None = None

    @property
    def text(self) -> str:
        charset = self.encoding
        if not charset:
            content_type = self.headers.get("content-type", "")
            match = re.search(r"charset=([A-Za-z0-9._-]+)", content_type)
            charset = match.group(1) if match else "utf-8"
        try:
            return self.content.decode(charset, errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text.lstrip("\ufeff"))


async def default_resolver(host: str) -> list[str]:
    """真实 DNS 解析；测试通过注入 resolver 避免任何网络解析。"""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def is_public_ip(address: str) -> bool:
    """仅允许全球可路由地址；回环、私网、链路本地、保留、组播等一律拒绝。"""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        ip.is_multicast
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    return bool(ip.is_global)


def is_pilot_egress_proxy_ip(address: str) -> bool:
    """仅返回 Docker Desktop 出口代理使用的特殊地址段；默认策略绝不使用。"""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip in network for network in PILOT_EGRESS_PROXY_NETWORKS)


def host_allowed(host: str, allowed_domains: Sequence[str]) -> bool:
    normalized = host.strip().rstrip(".").lower()
    if not normalized:
        return False
    for domain in allowed_domains:
        candidate = domain.strip().rstrip(".").lower()
        if not candidate:
            continue
        if normalized == candidate or normalized.endswith("." + candidate):
            return True
    return False


def normalize_path(raw_path: str) -> str:
    decoded = unquote(raw_path or "/")
    if any(segment == ".." for segment in decoded.split("/")):
        raise BlockedRequestError("path_traversal_not_allowed")
    normalized = posixpath.normpath(decoded or "/")
    if not normalized.startswith("/"):
        normalized = "/" + normalized
    if decoded.endswith("/") and normalized != "/":
        normalized += "/"
    return normalized


def path_allowed(path: str, allowed_paths: Sequence[str] | None) -> bool:
    if not allowed_paths:
        return True
    normalized = normalize_path(path)
    for prefix in allowed_paths:
        candidate = unquote(prefix or "")
        if not candidate:
            continue
        if not candidate.startswith("/"):
            candidate = "/" + candidate
        if candidate.endswith("/"):
            if normalized == candidate.rstrip("/") or normalized.startswith(candidate):
                return True
        elif normalized == candidate or normalized.startswith(candidate + "/"):
            return True
    return False


class SafeHttpClient:
    """带 SSRF 防护的异步 GET 客户端。

    - 每一次请求（含重定向的每一跳）都重新校验 scheme、域名白名单、路径白名单与 DNS 结果；
    - 不自动跟随重定向，逐跳手工校验，最多 ``max_redirects`` 跳；
    - 拒绝 URL 中携带凭据、非 http/https 协议、私有/回环/链路本地/保留地址；
    - 默认不发起任何请求，只有调用 ``safe_get`` 才会请求。
    """

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        resolver: Resolver = default_resolver,
        timeout_s: float = DEFAULT_TIMEOUT_SECONDS,
        max_redirects: int = MAX_REDIRECTS,
        max_bytes: int = DEFAULT_MAX_BYTES,
        user_agent: str = DEFAULT_USER_AGENT,
        allow_desktop_egress_proxy: bool = False,
        egress_proxy_allowed_domains: Sequence[str] = (),
    ) -> None:
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            follow_redirects=False,
            timeout=timeout_s,
        )
        self.resolver = resolver
        self.timeout_s = timeout_s
        self.max_redirects = max_redirects
        self.max_bytes = max_bytes
        self.user_agent = user_agent
        # 仅真实联调脚本在负责人批准后显式开启；默认严格拒绝特殊地址段。
        self.allow_desktop_egress_proxy = allow_desktop_egress_proxy
        self.egress_proxy_allowed_domains = tuple(egress_proxy_allowed_domains)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _validate_url(
        self,
        url: str,
        allowed_domains: Sequence[str],
        allowed_paths: Sequence[str] | None,
    ) -> tuple[str, str, str, int]:
        try:
            parts = urlsplit(url)
        except ValueError as exc:
            raise BlockedRequestError("invalid_url") from exc
        scheme = parts.scheme.lower()
        if scheme not in {"http", "https"}:
            raise BlockedRequestError("scheme_not_allowed")
        if parts.username is not None or parts.password is not None:
            raise BlockedRequestError("credentials_in_url_not_allowed")
        try:
            host = (parts.hostname or "").rstrip(".").lower()
        except ValueError as exc:
            raise BlockedRequestError("invalid_host") from exc
        if not host:
            raise BlockedRequestError("missing_host")
        if not host_allowed(host, allowed_domains):
            raise BlockedRequestError(f"domain_not_allowed:{host}")
        try:
            port = parts.port
        except ValueError as exc:
            raise BlockedRequestError("invalid_port") from exc
        if port is None:
            port = 443 if scheme == "https" else 80
        if not (1 <= port <= 65535):
            raise BlockedRequestError("invalid_port")
        try:
            normalized_path = normalize_path(parts.path or "/")
        except BlockedRequestError as exc:
            raise BlockedRequestError(str(exc)) from exc
        if not path_allowed(normalized_path, allowed_paths):
            raise BlockedRequestError(f"path_not_allowed:{normalized_path}")
        return scheme, host, normalized_path, port

    async def _validate_host(self, host: str) -> None:
        # 字面量 IP 直接检查；域名通过注入解析器取得全部 A/AAAA 地址后逐一检查。
        try:
            ipaddress.ip_address(host)
        except ValueError:
            is_literal_ip = False
        else:
            is_literal_ip = True
        if is_literal_ip:
            if not is_public_ip(host):
                raise BlockedRequestError(f"non_public_ip_blocked:{host}")
            return
        else:
            try:
                addresses = list(await self.resolver(host))
            except Exception as exc:  # noqa: BLE001 - DNS 失败一律拒绝
                raise BlockedRequestError(f"dns_resolution_failed:{host}") from exc
        if not addresses:
            raise BlockedRequestError(f"dns_resolution_empty:{host}")
        proxy_exception_applies = (
            self.allow_desktop_egress_proxy
            and host_allowed(host, self.egress_proxy_allowed_domains)
        )
        for address in addresses:
            if is_public_ip(address):
                continue
            if proxy_exception_applies and is_pilot_egress_proxy_ip(address):
                continue
            raise BlockedRequestError(f"non_public_ip_blocked:{host}")

    async def safe_get(
        self,
        url: str,
        allowed_domains: Sequence[str],
        allowed_paths: Sequence[str] | None = None,
        *,
        max_redirects: int | None = None,
        timeout_s: float | None = None,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        robots_guard: "RobotsGuard | None" = None,
        check_robots: bool = True,
        max_bytes: int | None = None,
    ) -> HttpResponse:
        """校验并发起 GET；任何一跳校验失败时抛出异常且不会请求违规目标。"""
        limit = self.max_redirects if max_redirects is None else max_redirects
        if limit < 0:
            raise ValueError("max_redirects must be >= 0")
        body_limit = self.max_bytes if max_bytes is None else max_bytes
        current_url = url
        redirect_chain: list[str] = []
        hops = 0
        request_headers = {"User-Agent": self.user_agent, "Accept": "*/*"}
        if headers:
            request_headers.update({str(k): str(v) for k, v in headers.items()})

        while True:
            try:
                _scheme, host, normalized_path, _port = self._validate_url(
                    current_url, allowed_domains, allowed_paths
                )
                await self._validate_host(host)
                if check_robots and robots_guard is not None:
                    if not await robots_guard.can_fetch(host, normalized_path, self.user_agent):
                        raise RobotsDisallowedError(
                            f"robots_disallowed:{host}{normalized_path}",
                            url=current_url,
                        )
            except RobotsDisallowedError:
                raise
            except BlockedRequestError as exc:
                if hops > 0:
                    raise BlockedRedirectError(
                        f"blocked_redirect:{exc}", url=current_url
                    ) from exc
                raise

            started = time.perf_counter()
            try:
                response = await self._client.request(
                    "GET",
                    current_url,
                    headers=request_headers,
                    params=params if hops == 0 else None,
                    timeout=timeout_s if timeout_s is not None else self.timeout_s,
                    follow_redirects=False,
                )
            except httpx.TimeoutException as exc:
                raise SafeHttpError("request_timeout", url=current_url) from exc
            except httpx.HTTPError as exc:
                raise SafeHttpError(
                    f"http_error:{type(exc).__name__}", url=current_url
                ) from exc
            elapsed_ms = int((time.perf_counter() - started) * 1000)

            if response.status_code in REDIRECT_STATUSES:
                location = response.headers.get("location")
                if not location:
                    raise BlockedRedirectError("redirect_missing_location", url=current_url)
                if hops >= limit:
                    raise BlockedRedirectError("too_many_redirects", url=current_url)
                redirect_chain.append(current_url)
                current_url = urljoin(str(response.url), location)
                hops += 1
                continue

            if len(response.content) > body_limit:
                raise ResponseTooLargeError("response_too_large", url=current_url)
            headers_dict = {key.lower(): value for key, value in response.headers.items()}
            return HttpResponse(
                url=str(response.url),
                status_code=response.status_code,
                headers=headers_dict,
                content=response.content,
                elapsed_ms=elapsed_ms,
                redirect_chain=tuple(redirect_chain),
                encoding=response.encoding,
            )
