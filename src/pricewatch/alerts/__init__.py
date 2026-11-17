"""Alerting: filter change events by rules and deliver them to channels."""

from __future__ import annotations

import logging
from collections.abc import Sequence

from pricewatch.alerts.base import Alert, Notifier, format_money
from pricewatch.alerts.channels import (
    ConsoleNotifier,
    EmailNotifier,
    SlackNotifier,
    WebhookNotifier,
)
from pricewatch.alerts.rules import should_notify
from pricewatch.config import (
    AlertsConfig,
    Channel,
    ConsoleChannel,
    EmailChannel,
    SlackChannel,
    WebhookChannel,
)
from pricewatch.models import ChangeEvent

log = logging.getLogger(__name__)


def build_notifier(channel: Channel) -> Notifier:
    if isinstance(channel, SlackChannel):
        return SlackNotifier(channel)
    if isinstance(channel, WebhookChannel):
        return WebhookNotifier(channel)
    if isinstance(channel, EmailChannel):
        return EmailNotifier(channel)
    if isinstance(channel, ConsoleChannel):
        return ConsoleNotifier(channel)
    raise ValueError(f"unknown channel: {channel!r}")  # pragma: no cover


def dispatch_alerts(
    events: Sequence[ChangeEvent],
    config: AlertsConfig,
    notifiers: Sequence[Notifier] | None = None,
) -> int:
    """Send qualifying events to every channel as one digest each.

    A failing channel is logged and skipped, so it can neither block the other
    channels nor crash the scrape run. Events are marked ``notified`` if at
    least one channel accepted them. Returns the number of alerts sent.
    """
    selected = [(e, Alert.from_event(e)) for e in events]
    selected = [(e, a) for e, a in selected if should_notify(a, config.rules)]
    if not selected:
        return 0

    notifiers = notifiers if notifiers is not None else [build_notifier(c) for c in config.channels]
    alerts = [a for _, a in selected]
    delivered = False
    for notifier in notifiers:
        try:
            notifier.send(alerts)
            delivered = True
        except Exception as exc:
            log.error("alert channel %s failed: %s", notifier.name, exc)

    if delivered:
        for event, _ in selected:
            event.notified = True
    return len(alerts) if delivered else 0


__all__ = [
    "Alert",
    "Notifier",
    "build_notifier",
    "dispatch_alerts",
    "format_money",
    "should_notify",
]
