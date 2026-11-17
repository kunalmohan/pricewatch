"""Turn messy price strings ("£1,299.00", "1.299,00 €", "USD 49") into numbers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

_SYMBOLS = {"$": "USD", "£": "GBP", "€": "EUR", "₹": "INR", "¥": "JPY", "₩": "KRW"}
_ISO = re.compile(r"\b(USD|GBP|EUR|INR|JPY|CAD|AUD|CHF|KRW|CNY)\b", re.IGNORECASE)
_NUMBER = re.compile(r"\d[\d\s.,  ']*")


@dataclass(frozen=True)
class ParsedPrice:
    amount: Decimal
    currency: str | None

    @property
    def cents(self) -> int:
        return int((self.amount * 100).to_integral_value())


def _normalise_number(token: str, decimal_separator: str | None) -> str:
    token = re.sub(r"[\s  ']", "", token).strip(".,")
    has_dot, has_comma = "." in token, "," in token

    if decimal_separator == ",":
        return token.replace(".", "").replace(",", ".")
    if decimal_separator == ".":
        return token.replace(",", "")

    if has_dot and has_comma:
        # The separator that appears last is the decimal one.
        if token.rfind(",") > token.rfind("."):
            return token.replace(".", "").replace(",", ".")
        return token.replace(",", "")
    if has_comma:
        head, _, tail = token.rpartition(",")
        # "1,299" (3 trailing digits) is a thousands separator; "12,50" is a decimal.
        if len(tail) == 3 and head and "," not in head:
            return head + tail
        if token.count(",") > 1:
            return token.replace(",", "")
        return token.replace(",", ".")
    if has_dot and token.count(".") > 1:
        return token.replace(".", "")
    return token


def parse_price(
    text: str | None,
    decimal_separator: str | None = None,
    default_currency: str | None = None,
) -> ParsedPrice | None:
    """Parse a price string. Returns ``None`` if no number can be found."""
    if not text:
        return None
    text = text.strip()

    currency = default_currency
    for symbol, code in _SYMBOLS.items():
        if symbol in text:
            currency = code
            break
    else:
        if m := _ISO.search(text):
            currency = m.group(1).upper()

    match = _NUMBER.search(text)
    if not match:
        return None
    try:
        amount = Decimal(_normalise_number(match.group(0), decimal_separator))
    except InvalidOperation:
        return None
    if amount < 0:
        return None
    return ParsedPrice(amount=amount, currency=currency)
