"""Recognise bot-protection responses, including challenge pages served as HTTP 200.

Getting this right matters more than any evasion trick: a scraper that
silently stores a "Just a moment..." page as if it were a catalogue is worse
than one that fails loudly. Detection drives retries, slow-downs and escalation.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

# Phrases that identify a challenge/block page on their own, at any status or size.
_STRONG = {
    "cloudflare_challenge": re.compile(
        r"<title>\s*(just a moment\.\.\.|attention required! \| cloudflare)|"
        r"cdn-cgi/challenge-platform|cf-chl-|checking your browser before accessing",
        re.I,
    ),
    "akamai": re.compile(r"errors\.edgesuite\.net", re.I),
    "imperva": re.compile(r"_incapsula_resource|request unsuccessful\. incapsula", re.I),
    "perimeterx": re.compile(
        r"px-captcha|access to this page has been denied|press\s*&\s*hold", re.I
    ),
    "datadome": re.compile(r"captcha-delivery\.com|ddjskey", re.I),
    "generic_denied": re.compile(
        r"<title>\s*(access denied|forbidden|you have been blocked|pardon our interruption)",
        re.I,
    ),
}

# Weaker phrases that only count on short pages, since a catalogue may legitimately
# mention them (e.g. a product called "captcha solver").
_WEAK = re.compile(
    r"captcha|unusual traffic|are you a (robot|human)|verify you are (a )?human|"
    r"enable javascript and cookies|automated (access|requests)",
    re.I,
)
_WEAK_MAX_BYTES = 20_000

_BLOCK_STATUS = {403, 429}


@dataclass(frozen=True)
class BlockReason:
    kind: str  # short machine-friendly label, e.g. "cloudflare_challenge"
    detail: str

    def __str__(self) -> str:
        return f"{self.kind}: {self.detail}"


def detect_block(
    status: int, text: str, headers: Mapping[str, str] | None = None
) -> BlockReason | None:
    """Return why a response looks like bot protection, or ``None`` if it looks real."""
    headers = {k.lower(): v for k, v in (headers or {}).items()}

    if headers.get("cf-mitigated", "").lower() == "challenge":
        return BlockReason("cloudflare_challenge", "cf-mitigated: challenge header")

    for kind, pattern in _STRONG.items():
        if pattern.search(text):
            return BlockReason(kind, f"matched signature (HTTP {status})")

    if status in _BLOCK_STATUS:
        return BlockReason(f"http_{status}", "blocked or rate limited")

    if status >= 400 and _WEAK.search(text):
        return BlockReason("challenge_page", f"challenge wording on HTTP {status}")

    if status == 200 and len(text) < _WEAK_MAX_BYTES and _WEAK.search(text):
        return BlockReason("challenge_page", "short page with challenge wording")

    return None
