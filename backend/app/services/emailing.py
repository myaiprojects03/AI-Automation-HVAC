"""Email sending behind a small provider interface.

- OutboxProvider: no network. The message is stored in the `emails` table and marked sent.
- SmtpProvider: delivers over SMTP, e.g. a Mailtrap sandbox inbox (nothing reaches real people).
Every email is stored in the `emails` table either way, so the dashboard can show it.

A row is committed as "queued" before the send, then becomes "sent" or "failed". One that stays "queued" means
the process stopped mid-send: it may or may not have gone out, so automation never sends it again
(see `prior_send`); the error monitor lists it for a person to decide.
"""
import logging
import smtplib
import time
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import utcnow
from app.models import Email, Lead

log = logging.getLogger(__name__)


@dataclass
class Outgoing:
    to: str
    subject: str
    text: str
    html: str
    headers: dict[str, str] = field(default_factory=dict)  # e.g. List-Unsubscribe


class EmailProvider(Protocol):
    name: str

    def send(self, msg: Outgoing) -> None: ...


class OutboxProvider:
    name = "outbox"

    def send(self, msg: Outgoing) -> None:
        return None


RETRY_DELAYS = (1.5, 3.0, 6.0)  # seconds between attempts when the server says "slow down"


def _is_retryable(exc: Exception) -> bool:
    """Rate limits (Mailtrap's free sandbox allows roughly one email per second) and 4xx temporary failures."""
    if isinstance(exc, smtplib.SMTPServerDisconnected):
        return True
    code = getattr(exc, "smtp_code", None)
    if code is None:
        return False
    text = str(getattr(exc, "smtp_error", b"")).lower()
    return 400 <= code < 500 or "too many" in text or "rate" in text


class SmtpProvider:
    name = "smtp"

    def _send_once(self, mime: EmailMessage) -> None:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
            smtp.ehlo()
            if smtp.has_extn("starttls"):
                smtp.starttls()
                smtp.ehlo()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(mime)

    def send(self, msg: Outgoing) -> None:
        mime = EmailMessage()
        mime["From"] = formataddr((settings.from_name, settings.from_email))
        mime["To"] = msg.to
        mime["Subject"] = msg.subject
        for name, value in msg.headers.items():
            mime[name] = value
        mime.set_content(msg.text)
        mime.add_alternative(msg.html, subtype="html")

        for attempt, delay in enumerate((*RETRY_DELAYS, None)):
            try:
                return self._send_once(mime)
            except (smtplib.SMTPException, OSError) as exc:
                if delay is None or not _is_retryable(exc):
                    raise
                log.warning("SMTP send hit a retryable error (%s); retry %d in %.1fs", exc, attempt + 1, delay)
                time.sleep(delay)


def get_provider() -> EmailProvider:
    if settings.email_provider == "smtp":
        return SmtpProvider()
    return OutboxProvider()


def prior_send(db: Session, lead_id: int, kind: str, since: datetime | None = None) -> Email | None:
    """An earlier email of this kind that was sent, or may have been ("queued": still sending, or interrupted).
    Check this before an automatic send. Failed ones don't count, so they can be retried. A "sent" one wins."""
    stmt = select(Email).where(Email.lead_id == lead_id, Email.kind == kind, Email.status.in_(("sent", "queued")))
    if since is not None:
        stmt = stmt.where(Email.created_at >= since)
    return db.scalars(stmt.order_by(Email.status.desc(), Email.id.desc()).limit(1)).first()


def send_lead_email(db: Session, lead: Lead, kind: str, msg: Outgoing, provider: EmailProvider | None = None) -> Email:
    """Record the email, try to send it, and store the outcome. Never raises on a send failure.

    Commits the session (including the caller's pending changes) before sending."""
    provider = provider or get_provider()
    row = Email(
        lead_id=lead.id,
        kind=kind,
        to_email=msg.to,
        subject=msg.subject,
        body_text=msg.text,
        body_html=msg.html,
        status="queued",
        provider=provider.name,
    )
    db.add(row)
    # Commit, don't just flush: an open write holds SQLite's only write lock for the whole send and its
    # retries, and every other writer fails with "database is locked". It also keeps a record if we crash.
    db.commit()
    try:
        provider.send(msg)
        row.status = "sent"
        row.sent_at = utcnow()
    except Exception as exc:  # noqa: BLE001 - any provider failure is recorded, not raised
        log.exception("Email %s to %s failed", kind, msg.to)
        row.status = "failed"
        row.error = str(exc)[:500]
    db.commit()
    return row
