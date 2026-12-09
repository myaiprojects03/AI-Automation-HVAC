"""Contact matching and lead intake. Matching on email or phone is what
prevents duplicate contacts when the same person writes in twice."""
import re
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import Contact, Lead


def normalize_email(email: str | None) -> str | None:
    email = (email or "").strip().lower()
    return email or None


def normalize_phone(phone: str | None) -> str | None:
    """US numbers to E.164 (+1XXXXXXXXXX). Returns None if there are no digits."""
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return None
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    return "+" + digits


@dataclass
class LeadInput:
    first_name: str
    last_name: str
    message: str
    source: str = "website"
    email: str | None = None
    phone: str | None = None
    address: str | None = None
    city: str | None = None
    state: str | None = None
    zip_code: str | None = None


def find_contact(db: Session, email: str | None, phone: str | None) -> Contact | None:
    conditions = []
    if email:
        conditions.append(Contact.email == email)
    if phone:
        conditions.append(Contact.phone == phone)
    if not conditions:
        return None
    return db.scalars(select(Contact).where(or_(*conditions))).first()


def create_lead(db: Session, data: LeadInput) -> tuple[Lead, bool]:
    """Create a lead, reusing the contact if the email or phone is already known.
    Returns (lead, contact_was_existing)."""
    email = normalize_email(data.email)
    phone = normalize_phone(data.phone)
    contact = find_contact(db, email, phone)
    existing = contact is not None

    if contact is None:
        contact = Contact(
            first_name=data.first_name.strip(),
            last_name=data.last_name.strip(),
            email=email,
            phone=phone,
            address=data.address,
            city=data.city,
            state=data.state,
            zip_code=data.zip_code,
        )
        db.add(contact)
    else:
        # Fill gaps on the existing record, never overwrite what we already know.
        for field, value in (
            ("email", email),
            ("phone", phone),
            ("address", data.address),
            ("city", data.city),
            ("state", data.state),
            ("zip_code", data.zip_code),
        ):
            if value and not getattr(contact, field):
                setattr(contact, field, value)

    lead = Lead(contact=contact, source=data.source, message=data.message.strip(), status="new")
    db.add(lead)
    db.commit()
    return lead, existing
