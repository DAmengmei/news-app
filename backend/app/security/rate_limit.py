"""账号 + IP 双维度滑动窗口失败限流（进程内）。

- 登录/二次验证失败按账号键与 IP 键分别记录；
- 达到阈值后返回重试等待秒数，由 API 返回 429 + Retry-After；
- clock 可注入，便于测试时间窗口重置。
"""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict


class RateLimiter:
    def __init__(
        self,
        *,
        max_account_failures: int = 5,
        max_ip_failures: int = 20,
        window_seconds: float = 900.0,
        clock=time.monotonic,
    ) -> None:
        self.max_account_failures = max(1, int(max_account_failures))
        self.max_ip_failures = max(1, int(max_ip_failures))
        self.window_seconds = max(1.0, float(window_seconds))
        self.clock = clock
        self._failures: dict[str, list[float]] = defaultdict(list)
        self._lock = asyncio.Lock()

    def _prune(self, key: str, now: float) -> None:
        cutoff = now - self.window_seconds
        entries = [entry for entry in self._failures.get(key, []) if entry > cutoff]
        if entries:
            self._failures[key] = entries
        else:
            self._failures.pop(key, None)

    async def retry_after(self, account_key: str, ip_key: str | None = None) -> float:
        async with self._lock:
            now = float(self.clock())
            retry = 0.0
            for key, limit in (
                (account_key, self.max_account_failures),
                (ip_key, self.max_ip_failures),
            ):
                if not key:
                    continue
                self._prune(key, now)
                entries = self._failures.get(key, [])
                if len(entries) >= limit:
                    remaining = self.window_seconds - (now - entries[0])
                    retry = max(retry, remaining)
            return min(self.window_seconds, max(0.0, retry))

    async def record_failure(self, account_key: str, ip_key: str | None = None) -> None:
        async with self._lock:
            now = float(self.clock())
            for key in (account_key, ip_key):
                if key:
                    self._failures[key].append(now)
                    self._prune(key, now)

    async def reset(self, account_key: str) -> None:
        async with self._lock:
            self._failures.pop(account_key, None)

    async def clear_all(self) -> None:
        async with self._lock:
            self._failures.clear()
