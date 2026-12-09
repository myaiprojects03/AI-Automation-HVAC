import smtplib

import pytest

from app.services import emailing
from app.services.emailing import Outgoing, SmtpProvider

MSG = Outgoing("a@example.com", "Subject", "text", "<p>text</p>")


class FakeSMTP:
    """Stands in for smtplib.SMTP. `failures` is a list of exceptions to raise on successive sends."""

    failures: list[Exception] = []
    sent = 0

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def ehlo(self):
        pass

    def has_extn(self, name):
        return False

    def login(self, user, password):
        pass

    def send_message(self, mime):
        if FakeSMTP.failures:
            raise FakeSMTP.failures.pop(0)
        FakeSMTP.sent += 1


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    FakeSMTP.failures, FakeSMTP.sent = [], 0
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(emailing.time, "sleep", lambda s: None)


def rate_limit():
    return smtplib.SMTPDataError(550, b"5.7.0 Too many emails per second. Please upgrade your plan")


def test_rate_limit_is_retried_then_succeeds():
    FakeSMTP.failures = [rate_limit(), rate_limit()]
    SmtpProvider().send(MSG)
    assert FakeSMTP.sent == 1


def test_rate_limit_gives_up_after_the_retries():
    FakeSMTP.failures = [rate_limit() for _ in range(10)]
    with pytest.raises(smtplib.SMTPDataError):
        SmtpProvider().send(MSG)
    assert FakeSMTP.sent == 0
    assert len(FakeSMTP.failures) == 10 - (len(emailing.RETRY_DELAYS) + 1)


def test_permanent_errors_are_not_retried():
    FakeSMTP.failures = [smtplib.SMTPDataError(550, b"5.1.1 mailbox does not exist"), rate_limit()]
    with pytest.raises(smtplib.SMTPDataError):
        SmtpProvider().send(MSG)
    assert len(FakeSMTP.failures) == 1  # only the first was consumed
