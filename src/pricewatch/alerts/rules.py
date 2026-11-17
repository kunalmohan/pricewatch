from __future__ import annotations

from pricewatch.alerts.base import Alert
from pricewatch.config import AlertRules


def should_notify(alert: Alert, rules: AlertRules) -> bool:
    """Apply the user's rules: which kinds matter, and are price moves big enough?"""
    if alert.kind not in rules.notify_on:
        return False
    if alert.kind in {"drop", "increase"}:
        if alert.old_price_cents is None or alert.new_price_cents is None:
            return False
        delta = abs(alert.new_price_cents - alert.old_price_cents) / 100
        pct = abs(alert.pct) if alert.pct is not None else 0.0
        return pct >= rules.min_change_pct and delta >= rules.min_change_abs
    return True
