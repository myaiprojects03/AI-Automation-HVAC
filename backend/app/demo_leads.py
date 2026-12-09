"""Generates a random fictional inquiry, for the dashboard's "Simulate a new lead" button."""
import random

from faker import Faker
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.demo_data import AREA_CODES, EMAIL_DOMAINS, EMERGENCIES, HIGH_URGENCY_PHRASES, SERVICES
from app.models import Contact
from app.service_area import CITIES
from app.services.contacts import LeadInput, find_contact

fake = Faker("en_US")


def _is_taken(db: Session, email: str | None, phone: str) -> bool:
    return find_contact(db, email, phone) is not None


def random_lead(db: Session, emergency: bool = False, no_email: bool = False) -> LeadInput:
    """A brand-new fictional person: retries until the email and phone are not already in the database,
    so "Simulate lead" never silently lands on an existing contact."""
    for _ in range(100):
        lead = _random_lead(emergency, no_email)
        if not _is_taken(db, lead.email, lead.phone or ""):
            return lead
    return lead


def _random_lead(emergency: bool, no_email: bool) -> LeadInput:
    rng = random.Random()
    if emergency:
        _, message = rng.choice(EMERGENCIES)
    else:
        service = rng.choice(list(SERVICES))
        message = rng.choice(SERVICES[service][0])
        if rng.random() < 0.3:
            message += " " + rng.choice(HIGH_URGENCY_PHRASES)

    source = "phone" if no_email else rng.choice(["website", "facebook", "email"])
    if source == "phone":
        message = "Voicemail transcript: " + message

    city, zips = rng.choice(list(CITIES.items()))
    first, last = fake.first_name(), fake.last_name()
    email = None if no_email else f"{first}.{last}{rng.randint(100, 999)}@{rng.choice(EMAIL_DOMAINS)}".lower().replace(" ", "").replace("'", "")
    phone = f"+1{rng.choice(AREA_CODES)}555{rng.randint(100, 199):04d}"
    return LeadInput(
        first_name=first, last_name=last, email=email, phone=phone, message=message, source=source,
        address=fake.street_address(), city=city, state="CO", zip_code=rng.choice(zips),
    )


def returning_customer_lead(db: Session) -> LeadInput | None:
    """A new inquiry from someone already in the database. Proves duplicate prevention."""
    contact = db.scalars(select(Contact).order_by(func.random())).first()
    if contact is None:
        return None
    base = random_lead(db)
    # Same person, sometimes writing from a differently formatted phone number.
    phone = contact.phone
    if phone and phone.startswith("+1") and random.random() < 0.5:
        d = phone[2:]
        phone = f"({d[:3]}) {d[3:6]}-{d[6:]}"
    return LeadInput(
        first_name=contact.first_name, last_name=contact.last_name, email=contact.email, phone=phone,
        message=base.message, source=base.source, address=contact.address, city=contact.city,
        state=contact.state, zip_code=contact.zip_code,
    )
