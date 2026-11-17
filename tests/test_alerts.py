import httpx
import pytest
import respx

from pricewatch.alerts import Alert, dispatch_alerts, format_money, should_notify
from pricewatch.alerts.channels import EmailNotifier, SlackNotifier, WebhookNotifier
from pricewatch.config import AlertRules, AlertsConfig, EmailChannel, SlackChannel, WebhookChannel
from pricewatch.models import ChangeEvent, Product


def make_alert(kind="drop", old=10000, new=8000, pct=-20.0, url="https://x.test/p"):
    return Alert(kind, "shop", "Widget", url, "USD", old, new, pct)


def make_event(kind="drop", old=10000, new=8000, pct=-20.0):
    product = Product(site="shop", external_id="1", name="Widget", url="https://x.test/p",
                      currency="USD")
    return ChangeEvent(kind=kind, old_price_cents=old, new_price_cents=new, pct=pct,
                       product=product, notified=False)


def test_format_money():
    assert format_money(123456, "USD") == "$1,234.56"
    assert format_money(1000, "CHF") == "10.00 CHF"
    assert format_money(None, "USD") == "n/a"


def test_one_line_for_drop():
    assert make_alert().one_line() == (
        "[shop] Price drop: Widget - $100.00 -> $80.00 (-20.0%)"
    )


@pytest.mark.parametrize(
    ("alert", "rules", "expected"),
    [
        (make_alert(pct=-20.0), AlertRules(min_change_pct=5), True),
        (make_alert(old=10000, new=9800, pct=-2.0), AlertRules(min_change_pct=5), False),
        (make_alert(old=10000, new=9000, pct=-10.0), AlertRules(min_change_abs=50), False),
        (make_alert(kind="new"), AlertRules(), False),  # 'new' not in default notify_on
        (make_alert(kind="new"), AlertRules(notify_on={"new"}), True),
        (make_alert(kind="increase", old=1000, new=1100, pct=10.0),
         AlertRules(notify_on={"drop"}), False),
        (make_alert(kind="back_in_stock"), AlertRules(), True),
    ],
)
def test_should_notify(alert, rules, expected):
    assert should_notify(alert, rules) is expected


class Recorder:
    name = "recorder"

    def __init__(self, fail=False):
        self.fail, self.sent = fail, []

    def send(self, alerts):
        if self.fail:
            raise RuntimeError("channel down")
        self.sent.append(alerts)


def test_dispatch_sends_one_digest_and_marks_notified():
    rec = Recorder()
    events = [make_event(), make_event(new=9900, pct=-1.0)]  # second is below threshold
    sent = dispatch_alerts(events, AlertsConfig(), notifiers=[rec])
    assert sent == 1 and len(rec.sent) == 1 and len(rec.sent[0]) == 1
    assert events[0].notified is True and events[1].notified is False


def test_dispatch_isolates_failing_channel():
    good, bad = Recorder(), Recorder(fail=True)
    events = [make_event()]
    assert dispatch_alerts(events, AlertsConfig(), notifiers=[bad, good]) == 1
    assert events[0].notified is True


def test_dispatch_not_marked_when_every_channel_fails():
    events = [make_event()]
    assert dispatch_alerts(events, AlertsConfig(), notifiers=[Recorder(fail=True)]) == 0
    assert events[0].notified is False


def test_dispatch_with_nothing_qualifying_sends_nothing():
    rec = Recorder()
    assert dispatch_alerts([make_event(pct=-1.0, new=9900)], AlertsConfig(), [rec]) == 0
    assert rec.sent == []


@respx.mock
def test_slack_posts_text():
    route = respx.post("https://hooks.slack.test/x").respond(200)
    SlackNotifier(SlackChannel(webhook_url="https://hooks.slack.test/x")).send([make_alert()])
    body = route.calls[0].request.content.decode()
    assert "Widget" in body and "$80.00" in body


@respx.mock
def test_slack_error_raises():
    respx.post("https://hooks.slack.test/x").respond(500)
    with pytest.raises(httpx.HTTPStatusError):
        SlackNotifier(SlackChannel(webhook_url="https://hooks.slack.test/x")).send([make_alert()])


@respx.mock
def test_webhook_posts_structured_json_with_headers():
    route = respx.post("https://hook.test/in").respond(200)
    cfg = WebhookChannel(url="https://hook.test/in", headers={"X-Key": "k"})
    WebhookNotifier(cfg).send([make_alert()])
    req = route.calls[0].request
    assert req.headers["x-key"] == "k"
    import json

    payload = json.loads(req.content)
    assert payload["alerts"][0]["new_price"] == 80.0 and payload["source"] == "pricewatch"


def test_email_sends_digest():
    log = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            log.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context):
            log.append(("tls",))

        def login(self, u, p):
            log.append(("login", u))

        def send_message(self, msg):
            log.append(("send", msg["To"], msg["Subject"], msg.get_content()))

    cfg = EmailChannel(smtp_host="smtp.test", sender="a@x.test", recipients=["b@x.test"],
                       username="u", password="p")
    EmailNotifier(cfg, smtp_factory=FakeSMTP).send([make_alert()])
    assert [e[0] for e in log] == ["connect", "tls", "login", "send"]
    assert "b@x.test" in log[-1][1] and "Widget" in log[-1][3]
