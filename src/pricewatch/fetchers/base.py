from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class FetchError(Exception):
    """A page could not be retrieved."""


class BlockedByRobots(FetchError):
    """robots.txt disallows fetching this URL for our user agent."""


class BlockedError(FetchError):
    """The site served bot protection (challenge, 403/429) and retries did not clear it.

    Distinct from other fetch errors so callers can escalate to a stronger
    fetcher instead of giving up.
    """

    def __init__(self, message: str, reason: str = "blocked") -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class FetchResult:
    url: str  # URL that was requested
    final_url: str  # URL after redirects (used to resolve relative links)
    status: int
    text: str


class Fetcher(Protocol):
    def fetch(self, url: str) -> FetchResult: ...

    def close(self) -> None: ...
