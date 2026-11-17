from decimal import Decimal

import pytest

from pricewatch.parsing import parse_price


@pytest.mark.parametrize(
    ("text", "amount", "currency"),
    [
        ("$19.99", "19.99", "USD"),
        ("£51.77", "51.77", "GBP"),
        ("€ 1.299,00", "1299.00", "EUR"),
        ("1,299.50 USD", "1299.50", "USD"),
        ("₹ 12,34,567.00", "1234567.00", "INR"),
        ("12,50 €", "12.50", "EUR"),
        ("1,299", "1299", None),
        ("USD 49", "49", "USD"),
        ("  $ 1 299.99 ", "1299.99", "USD"),
        ("1'299.00 CHF", "1299.00", "CHF"),
    ],
)
def test_parse_price_formats(text, amount, currency):
    parsed = parse_price(text)
    assert parsed is not None
    assert parsed.amount == Decimal(amount)
    assert parsed.currency == currency


def test_cents_rounding():
    assert parse_price("$19.99").cents == 1999
    assert parse_price("$20").cents == 2000


@pytest.mark.parametrize("text", [None, "", "Out of stock", "free"])
def test_unparseable_returns_none(text):
    assert parse_price(text) is None


def test_forced_decimal_separator():
    assert parse_price("1.299", decimal_separator=",").amount == Decimal("1299")
    assert parse_price("1.299", decimal_separator=".").amount == Decimal("1.299")


def test_default_currency_used_when_missing():
    assert parse_price("49.00", default_currency="EUR").currency == "EUR"
