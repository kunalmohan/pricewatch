"""Delivery channels: console, Slack, generic webhook, SMTP email."""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage

import httpx
from rich.console import Console

from pricewatch.alerts.base import Alert
from pricewatch.config import ConsoleChannel, EmailChannel, SlackChannel, WebhookChannel

MAX_LINES = 25  # keep digests readable in Slack / email


def _digest_lines(alerts: list[Alert]) -> list[str]:
    lines = [a.one_line() for a in alerts[:MAX_LINES]]
    if len(alerts) > MAX_LINES:
        lines.append(f"...and {len(alerts) - MAX_LINES} more")
    return lines


class ConsoleNotifier:
    name = "console"

    def __init__(self, cfg: ConsoleChannel | None = None, console: Console | None = None) -> None:
        self._console = console or Console()

    def send(self, alerts: list[Alert]) -> None:
        for line in _digest_lines(alerts):
            self._console.print(f"[bold yellow]ALERT[/] {line}", markup=True, highlight=False)


class SlackNotifier:
    name = "slack"

    def __init__(self, cfg: SlackChannel, client: httpx.Client | None = None) -> None:
        self._url = cfg.webhook_url
        self._client = client or httpx.Client(timeout=10)

    def send(self, alerts: list[Alert]) -> None:
        text = f"*pricewatch: {len(alerts)} update(s)*\n" + "\n".join(
            f"• <{a.product_url}|{a.product_name}> ({a.site}): {a.one_line().split(': ', 1)[1]}"
            if a.product_url
            else f"• {a.one_line()}"
            for a in alerts[:MAX_LINES]
        )
        if len(alerts) > MAX_LINES:
            text += f"\n...and {len(alerts) - MAX_LINES} more"
        resp = self._client.post(self._url, json={"text": text})
        resp.raise_for_status()


class WebhookNotifier:
    """POSTs structured JSON, so it can feed Zapier, n8n, Make, or your own API."""

    name = "webhook"

    def __init__(self, cfg: WebhookChannel, client: httpx.Client | None = None) -> None:
        self._cfg = cfg
        self._client = client or httpx.Client(timeout=10)

    def send(self, alerts: list[Alert]) -> None:
        resp = self._client.post(
            self._cfg.url,
            json={"source": "pricewatch", "alerts": [a.to_dict() for a in alerts]},
            headers=self._cfg.headers,
        )
        resp.raise_for_status()


class EmailNotifier:
    name = "email"

    def __init__(self, cfg: EmailChannel, smtp_factory=smtplib.SMTP) -> None:
        self._cfg = cfg
        self._smtp_factory = smtp_factory

    def send(self, alerts: list[Alert]) -> None:
        cfg = self._cfg
        msg = EmailMessage()
        msg["Subject"] = f"pricewatch: {len(alerts)} price update(s)"
        msg["From"] = cfg.sender
        msg["To"] = ", ".join(cfg.recipients)
        msg.set_content("\n".join(_digest_lines(alerts)))
        with self._smtp_factory(cfg.smtp_host, cfg.smtp_port, timeout=20) as smtp:
            if cfg.use_tls:
                smtp.starttls(context=ssl.create_default_context())
            if cfg.username:
                smtp.login(cfg.username, cfg.password or "")
            smtp.send_message(msg)
