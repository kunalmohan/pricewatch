"""HTTP fetcher that presents a real browser's TLS/HTTP2 fingerprint.

Plain Python HTTP clients are recognisable from the TLS handshake alone (JA3/JA4),
whatever headers they send. ``curl_cffi`` replays a genuine Chrome/Safari
handshake and header order, which is enough for many fingerprint-based checks
without paying for a full browser.

Requires the optional ``stealth`` extra: ``pip install 'pricewatch[stealth]'``.
"""

from __future__ import annotations

from typing import Any

from pricewatch.config import Settings, SiteConfig
from pricewatch.fetchers.http import HttpFetcher

try:
    from curl_cffi import requests as curl_requests
    from curl_cffi.requests.exceptions import RequestException
except ImportError as exc:  # pragma: no cover - exercised only without the extra
    raise ImportError(
        "fetcher 'impersonate' needs curl_cffi. Install it with: pip install 'pricewatch[stealth]'"
    ) from exc


class ImpersonateFetcher(HttpFetcher):
    transport_errors = (RequestException,)

    def __init__(self, site: SiteConfig, settings: Settings, **kwargs: Any) -> None:
        self._profile = site.impersonate
        super().__init__(site, settings, **kwargs)

    def _make_client(self, proxy: str | None) -> Any:
        proxies = {"http": proxy, "https": proxy} if proxy else None
        return curl_requests.Session(
            impersonate=self._profile,
            proxies=proxies,
            timeout=20,
            allow_redirects=True,
        )

    def _request_headers(self) -> dict[str, str]:
        # curl_cffi emits the impersonated browser's own header set and ordering.
        # Overriding it with ours would make the fingerprint *less* coherent, so
        # only explicit per-site headers are layered on top.
        return dict(self.site.headers)
