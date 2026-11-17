"""Polite HTTP fetcher: retries, rate limiting, UA/proxy rotation, robots.txt."""

from __future__ import annotations

import itertools
import logging
import random
import time
from collections.abc import Callable
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from pricewatch.config import Settings, SiteConfig
from pricewatch.fetchers.base import BlockedByRobots, FetchError, FetchResult

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}
MAX_RETRY_AFTER = 120.0  # never sleep longer than this because a server asked


class HttpFetcher:
    def __init__(
        self,
        site: SiteConfig,
        settings: Settings,
        *,
        client: httpx.Client | None = None,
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
        self._proxies = itertools.cycle(settings.proxies) if settings.proxies else None
        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=httpx.Timeout(20.0, connect=10.0), follow_redirects=True
        )
        self._last_request_at = 0.0
        self._robots: dict[str, RobotFileParser | None] = {}
        self._ua = next(self._user_agents)

    # -- public API ---------------------------------------------------------

    def fetch(self, url: str) -> FetchResult:
        if self.site.respect_robots and not self._allowed_by_robots(url):
            raise BlockedByRobots(f"robots.txt disallows {url}")

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._throttle()
            try:
                resp = self._request(url)
            except httpx.TransportError as exc:  # timeouts, connection resets, DNS...
                last_error = exc
                log.warning("%s: transport error on %s (attempt %d): %s",
                            self.site.name, url, attempt + 1, exc)
                self._rotate_identity()
                self._backoff(attempt)
                continue

            if resp.status_code in RETRYABLE_STATUS:
                last_error = FetchError(f"HTTP {resp.status_code} for {url}")
                log.warning("%s: HTTP %d on %s (attempt %d)",
                            self.site.name, resp.status_code, url, attempt + 1)
                self._rotate_identity()
                self._backoff(attempt, retry_after=resp.headers.get("Retry-After"))
                continue

            if resp.status_code >= 400:
                raise FetchError(f"HTTP {resp.status_code} for {url}")

            return FetchResult(
                url=url, final_url=str(resp.url), status=resp.status_code, text=resp.text
            )

        raise FetchError(
            f"giving up on {url} after {self.max_retries + 1} attempts"
        ) from last_error

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    # -- internals ----------------------------------------------------------

    def _request(self, url: str) -> httpx.Response:
        headers = {
            "User-Agent": self._ua,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9",
            **self.site.headers,
        }
        return self._client.get(url, headers=headers)

    def _rotate_identity(self) -> None:
        """After a failure, switch user agent (and proxy, if configured)."""
        self._ua = next(self._user_agents)
        if self._proxies and self._owns_client:
            proxy = next(self._proxies)
            self._client.close()
            self._client = httpx.Client(
                timeout=httpx.Timeout(20.0, connect=10.0),
                follow_redirects=True,
                proxy=proxy,
            )

    def _throttle(self) -> None:
        """Keep at least ``delay_seconds`` (+ jitter) between requests to a site."""
        if self.site.delay_seconds <= 0:
            return
        wait = self.site.delay_seconds * (1 + self._rng.random() * 0.25)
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
                resp = self._client.get(
                    f"{origin}/robots.txt", headers={"User-Agent": self._ua}
                )
                if resp.status_code == 200:
                    parser.parse(resp.text.splitlines())
                else:
                    parser = None  # no robots.txt (404 etc.) means everything is allowed
            except httpx.HTTPError:
                parser = None
            self._robots[origin] = parser
        parser = self._robots[origin]
        return True if parser is None else parser.can_fetch(self._ua, url)
