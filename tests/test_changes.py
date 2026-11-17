import pytest

from pricewatch.changes import ChangeKind, detect_changes


def detect(prev_price=1000, prev_stock=True, new_price=1000, new_stock=True, is_new=False):
    return detect_changes(
        is_new=is_new,
        prev_price_cents=prev_price,
        prev_in_stock=prev_stock,
        new_price_cents=new_price,
        new_in_stock=new_stock,
    )


def test_no_change():
    assert detect() == []


def test_new_product():
    (c,) = detect(is_new=True, prev_price=None, prev_stock=None, new_price=500)
    assert c.kind is ChangeKind.NEW and c.new_price_cents == 500


def test_price_drop_and_pct():
    (c,) = detect(new_price=800)
    assert c.kind is ChangeKind.DROP
    assert c.delta_cents == -200 and c.pct == -20.0


def test_price_increase():
    (c,) = detect(new_price=1100)
    assert c.kind is ChangeKind.INCREASE and c.pct == 10.0


def test_stock_transitions():
    assert detect(new_stock=False)[0].kind is ChangeKind.OUT_OF_STOCK
    assert detect(prev_stock=False, new_stock=True)[0].kind is ChangeKind.BACK_IN_STOCK


def test_price_and_stock_change_together():
    kinds = [c.kind for c in detect(new_price=900, new_stock=False)]
    assert kinds == [ChangeKind.DROP, ChangeKind.OUT_OF_STOCK]


def test_missing_new_price_is_not_a_change():
    assert detect(new_price=None) == []


def test_unknown_stock_is_ignored():
    assert detect(prev_stock=None, new_stock=False) == []
    assert detect(new_stock=None) == []


@pytest.mark.parametrize("old", [None, 0])
def test_pct_is_none_without_usable_baseline(old):
    from pricewatch.changes import Change

    assert Change(ChangeKind.INCREASE, old, 500).pct is None
