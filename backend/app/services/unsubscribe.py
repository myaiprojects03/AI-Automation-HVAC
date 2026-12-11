"""Opt-out from marketing email (follow-ups, campaigns, review requests).

Each contact gets a link that identifies them without a login. The token is `<contact id>.<signature>`
where the signature is an HMAC of the id under SECRET_KEY, so it can't be guessed or forged. (Rotating
SECRET_KEY invalidates links in emails already sent.)

Service emails (confirmations, reminders, emergency replies) are not marketing and are not blocked.
"""
import hashlib
import hmac

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import utcnow
from app.models import Activity, Contact, Lead


def _sig(contact_id: int) -> str:
    return hmac.new(settings.secret_key.encode(), f"unsubscribe:{contact_id}".encode(), hashlib.sha256).hexdigest()[:32]


def token_for(contact: Contact) -> str:
    return f"{contact.id}.{_sig(contact.id)}"


def page_url(contact: Contact) -> str:
    return f"{settings.public_base_url.rstrip('/')}/unsubscribe/{token_for(contact)}"


def one_click_url(contact: Contact) -> str:
    """For the List-Unsubscribe header: a mail app can POST here without opening a page."""
    base = settings.api_base_url or settings.public_base_url
    return f"{base.rstrip('/')}/api/public/unsubscribe/{token_for(contact)}"


def contact_from_token(db: Session, token: str) -> Contact | None:
    head, _, sig = token.partition(".")
    if not head.isdigit() or not sig or not hmac.compare_digest(sig, _sig(int(head))):
        return None
    return db.get(Contact, int(head))


def _note(db: Session, contact: Contact, text: str) -> None:
    latest = db.scalar(select(Lead).where(Lead.contact_id == contact.id).order_by(Lead.created_at.desc()).limit(1))
    if latest is not None:
        db.add(Activity(lead_id=latest.id, type="note", body=text))


def unsubscribe(db: Session, contact: Contact) -> bool:
    """Returns True if this changed anything (so repeat clicks don't spam the timeline)."""
    if contact.unsubscribed_at is not None:
        return False
    contact.unsubscribed_at = utcnow()
    _note(db, contact, "Customer unsubscribed from marketing email.")
    db.commit()
    return True


def resubscribe(db: Session, contact: Contact) -> bool:
    if contact.unsubscribed_at is None:
        return False
    contact.unsubscribed_at = None
    _note(db, contact, "Customer re-subscribed to marketing email.")
    db.commit()
    return True
