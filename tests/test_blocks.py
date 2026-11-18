import pytest

from pricewatch.fetchers.blocks import detect_block

CATALOGUE = "<html><body>" + "<div class='product'>Widget £10</div>" * 3 + "</body></html>"


@pytest.mark.parametrize(
    ("status", "text", "headers", "kind"),
    [
        (403, "<title>Just a moment...</title>", {}, "cloudflare_challenge"),
        (200, "<title>Just a moment...</title><script src='/cdn-cgi/challenge-platform/x'>",
         {}, "cloudflare_challenge"),
        (403, "x", {"CF-Mitigated": "challenge"}, "cloudflare_challenge"),
        (200, "<html><div id='px-captcha'></div></html>", {}, "perimeterx"),
        (403, "<script src='https://geo.captcha-delivery.com/c.js'>", {}, "datadome"),
        (200, "<iframe src='/_Incapsula_Resource?x=1'>", {}, "imperva"),
        (403, "<title>Access Denied</title>", {}, "generic_denied"),
        (429, "slow down", {}, "http_429"),
        (403, "nothing special", {}, "http_403"),
        (503, "Please complete the CAPTCHA to continue", {}, "challenge_page"),
        (200, "<html>Unusual traffic from your network. Are you a robot?</html>", {},
         "challenge_page"),
    ],
)
def test_detects_blocks(status, text, headers, kind):
    reason = detect_block(status, text, headers)
    assert reason is not None and reason.kind == kind


@pytest.mark.parametrize(
    ("status", "text"),
    [
        (200, CATALOGUE),
        (404, "<html>Not found</html>"),
        (500, "Internal error"),
        # A big legitimate page that merely mentions "captcha" must not be flagged.
        (200, CATALOGUE + "<p>Best captcha solver deals</p>" + "x" * 30_000),
    ],
)
def test_real_pages_are_not_flagged(status, text):
    assert detect_block(status, text) is None


def test_str_is_readable():
    assert "http_429" in str(detect_block(429, ""))
