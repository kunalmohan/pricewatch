"""Polite, block-aware HTTP fetcher.

Behaviours, in the order a request meets them:

* robots.txt is honoured (configurable per site)
* requests to a site are spaced by ``delay_seconds`` plus jitter, and that gap
  widens automatically after blocks and relaxes after successes
* each attempt sends a coherent browser header profile
* responses are checked for bot protection (see :mod:`pricewatch.fetchers.blocks`);
  a block rotates the identity (user agent profile and proxy), backs off, and retries
* if retries do not clear the block, :class:`BlockedError` is raised so a caller
  can escalate to a stronger fetcher
"""

from __future__ import annotations

import itertools
import logging
import random
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from pricewatch.config import Settings, SiteConfig
from pricewatch.fetchers.base import BlockedByRobots, BlockedError, FetchError, FetchResult
from pricewatch.fetchers.blocks import BlockReason, detect_block
from pricewatch.profiles import headers_for

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {408, 425, 500, 502, 503, 504}
MAX_RETRY_AFTER = 120.0  # never sleep longer than this because a server asked
MAX_SLOWDOWN = 8.0
MIN_DELAY_WHEN_BLOCKED = 1.0


class HttpFetcher:
    #: Exceptions that mean "the network failed", as opposed to "the server said no".
    transport_errors: tuple[type[Exception], ...] = (httpx.TransportError,)

    def __init__(
        self,
        site: SiteConfig,
        settings: Settings,
        *,
        client: Any | None = None,
        max_retries: int = 3,
        backoff_base: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self.site = site
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self._sleep = sleep
        self._rng = rng or random.Random()
        self._user_agents = itertools.cycle(settings.user_agents)
        pool = site.proxies or settings.proxies
        self._proxies = itertools.cycle(pool) if pool else None
        self._proxy = next(self._proxies) if self._proxies else None
        self._ua = next(self._user_agents)
        self._owns_client = client is None
        self._client = client if client is not None else self._make_client(self._proxy)
        self._last_request_at = 0.0
        self._slowdown = 1.0
        self._robots: dict[str, RobotFileParser | None] = {}

    # -- public API ---------------------------------------------------------

    def fetch(self, url: str) -> FetchResult:
        if self.site.respect_robots and not self._allowed_by_robots(url):
            raise BlockedByRobots(f"robots.txt disallows {url}")

        last_error: Exception | None = None
        last_block: BlockReason | None = None

        for attempt in range(self.max_retries + 1):
            self._throttle()
            try:
                resp = self._get(url, self._request_headers())
            except self.transport_errors as exc:  # timeouts, resets, DNS...
                last_error, last_block = exc, None
                log.warning("%s: network error on %s (attempt %d): %s",
                            self.site.name, url, attempt + 1, exc)
                self._rotate_identity()
                self._backoff(attempt)
                continue

            status = resp.status_code
            block = detect_block(status, resp.text, resp.headers)
            if block is not None:
                last_block, last_error = block, FetchError(f"HTTP {status} for {url}")
                self._slowdown = min(self._slowdown * 2, MAX_SLOWDOWN)
                log.warning("%s: blocked on %s (attempt %d): %s",
                            self.site.name, url, attempt + 1, block)
                self._rotate_identity()
                self._backoff(attempt, retry_after=resp.headers.get("Retry-After"))
                continue

            if status in RETRYABLE_STATUS:
                last_block, last_error = None, FetchError(f"HTTP {status} for {url}")
                log.warning("%s: HTTP %d on %s (attempt %d)",
                            self.site.name, status, url, attempt + 1)
                self._rotate_identity()
                self._backoff(attempt, retry_after=resp.headers.get("Retry-After"))
                continue

            if status >= 400:
                raise FetchError(f"HTTP {status} for {url}")

            self._slowdown = max(1.0, self._slowdown / 2)  # relax after success
            return FetchResult(url=url, final_url=str(resp.url), status=status, text=resp.text)

        if last_block is not None:
            raise BlockedError(
                f"blocked on {url} after {self.max_retries + 1} attempts ({last_block})",
                reason=last_block.kind,
            ) from last_error
        raise FetchError(
            f"giving up on {url} after {self.max_retries + 1} attempts"
        ) from last_error

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    # -- hooks for subclasses (e.g. TLS-impersonating fetcher) --------------

    def _make_client(self, proxy: str | None) -> Any:
        return httpx.Client(
            timeout=httpx.Timeout(20.0, connect=10.0), follow_redirects=True, proxy=proxy
        )

    def _get(self, url: str, headers: dict[str, str]) -> Any:
        return self._client.get(url, headers=headers)

    def _request_headers(self) -> dict[str, str]:
        return {**headers_for(self._ua), **self.site.headers}

    # -- internals ----------------------------------------------------------

    def _rotate_identity(self) -> None:
        """After a failure, switch user-agent profile and (if configured) proxy."""
        self._ua = next(self._user_agents)
        if self._proxies and self._owns_client:
            self._proxy = next(self._proxies)
            self._client.close()
            self._client = self._make_client(self._proxy)

    def _throttle(self) -> None:
        """Keep a gap of ``delay_seconds`` (+ jitter) between requests, widened after blocks."""
        base = self.site.delay_seconds
        if self._slowdown > 1:
            base = max(base, MIN_DELAY_WHEN_BLOCKED)
        if base <= 0:
            return
        wait = base * self._slowdown * (1 + self._rng.random() * 0.25)
        elapsed = time.monotonic() - self._last_request_at
        if self._last_request_at and elapsed < wait:
            self._sleep(wait - elapsed)
        self._last_request_at = time.monotonic()

    def _backoff(self, attempt: int, retry_after: str | None = None) -> None:
        if attempt >= self.max_retries:
            return
        delay = self.backoff_base * (2**attempt) * (1 + self._rng.random() * 0.25)
        if retry_after and retry_after.isdigit():
            delay = max(delay, float(retry_after))
        self._sleep(min(delay, MAX_RETRY_AFTER))

    def _allowed_by_robots(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            parser: RobotFileParser | None = RobotFileParser()
            try:
                resp = self._get(f"{origin}/robots.txt", {"User-Agent": self._ua})
                if resp.status_code == 200 and detect_block(200, resp.text) is None:
                    parser.parse(resp.text.splitlines())
                else:
                    parser = None  # missing/blocked robots.txt: treat as allow-all
            except self.transport_errors:
                parser = None
            self._robots[origin] = parser
        parser = self._robots[origin]
        return True if parser is None else parser.can_fetch(self._ua, url)
