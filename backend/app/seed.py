"""Seed the database with dummy HVAC leads.

Run from the backend folder:
    python -m app.seed            # seeds only if the leads table is empty
    python -m app.seed --reset    # wipes leads/contacts/reps/activities, then seeds

Everything here is fictional: Western names from Faker, reserved example.* email
domains, and 555-01xx phone numbers (the range reserved for fiction).
"""
import argparse
import os
import random
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from faker import Faker
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db import SessionLocal, utcnow
from app.migrate import upgrade
from app.demo_data import AREA_CODES, AVAILABILITY, EMAIL_DOMAINS, EMERGENCIES, HIGH_URGENCY_PHRASES, SERVICES
from app import emailtemplates
from app.config import settings
from app.models import Activity, Appointment, Campaign, Contact, Email, Lead, Rep, User, new_token
from app.security import hash_password
from app.service_area import CITIES

SEED = 42
NUM_RECENT_LEADS = 48
NUM_PAST_CUSTOMERS = 10

DEMO_USER_EMAIL = "demo@example.com"
# Dummy login for the seeded demo account. A hosted demo can override both, e.g. to make visitors non-admins.
DEMO_USER_PASSWORD = os.environ.get("DEMO_USER_PASSWORD") or "demo-password-123"
DEMO_USER_ROLE = os.environ.get("DEMO_USER_ROLE") or "admin"

REPS = [
    ("Ryan Callahan", "ryan.callahan@summitridge.example", "sales", False),
    ("Megan Fischer", "megan.fischer@summitridge.example", "sales", False),
    ("Daniel Whitaker", "daniel.whitaker@summitridge.example", "technician", True),
    ("Tyler Morgan", "tyler.morgan@summitridge.example", "technician", False),
    ("Olivia Brennan", "olivia.brennan@summitridge.example", "manager", False),
]

SOURCE_WEIGHTS = {"website": 35, "facebook": 25, "phone": 20, "email": 20}
# Target status mix for leads older than a few days.
STATUS_WEIGHTS = {
    "contacted": 10,
    "qualified": 12,
    "booked": 18,
    "estimate_sent": 16,
    "won": 14,
    "completed": 12,
    "lost": 18,
}


class Builder:
    def __init__(self, db: Session):
        self.db = db
        self.rng = random.Random(SEED)
        self.fake = Faker("en_US")
        Faker.seed(SEED)
        self.now = utcnow()
        self.used_emails: set[str] = set()
        self.used_phones: set[str] = set()
        self.reps: list[Rep] = []
        self.sales_reps: list[Rep] = []
        self.on_call: Rep | None = None
        self._rr = 0

    # ---- helpers ----
    def make_contact(self, with_email: bool = True) -> Contact:
        for _ in range(100):
            first, last = self.fake.first_name(), self.fake.last_name()
            email = None
            if with_email:
                local = f"{first}.{last}".lower().replace(" ", "").replace("'", "")
                if self.rng.random() < 0.3:
                    local += str(self.rng.randint(1, 99))
                email = f"{local}@{self.rng.choice(EMAIL_DOMAINS)}"
            phone = f"+1{self.rng.choice(AREA_CODES)}555{self.rng.randint(100, 199):04d}"
            if phone in self.used_phones or (email and email in self.used_emails):
                continue
            break
        self.used_phones.add(phone)
        if email:
            self.used_emails.add(email)
        city, zips = self.rng.choice(list(CITIES.items()))
        contact = Contact(
            first_name=first,
            last_name=last,
            email=email,
            phone=phone,
            address=self.fake.street_address(),
            city=city,
            state="CO",
            zip_code=self.rng.choice(zips),
        )
        self.db.add(contact)
        return contact

    def next_sales_rep(self) -> Rep:
        rep = self.sales_reps[self._rr % len(self.sales_reps)]
        self._rr += 1
        return rep

    def log(self, lead: Lead, type_: str, body: str, at: datetime) -> None:
        self.db.add(Activity(lead=lead, type=type_, body=body, created_at=at))

    def pick_status(self, age: timedelta) -> str:
        if age < timedelta(days=3):
            return self.rng.choices(["new", "contacted", "qualified"], [70, 15, 15])[0]
        statuses, weights = zip(*STATUS_WEIGHTS.items())
        return self.rng.choices(statuses, weights)[0]

    def future_slot(self) -> datetime:
        """A business-hours slot 1 to 6 days ahead, on the hour (UTC)."""
        tz = ZoneInfo(settings.timezone)
        while True:
            day = (self.now.astimezone(tz) + timedelta(days=self.rng.randint(1, 6))).date()
            if day.weekday() in settings.business_days:
                local = datetime.combine(day, time(self.rng.randint(settings.business_open_hour, settings.business_close_hour - 1)), tzinfo=tz)
                return local.astimezone(timezone.utc)

    # ---- builders ----
    def build_reps(self) -> None:
        for name, email, role, on_call in REPS:
            rep = Rep(name=name, email=email, role=role, is_on_call=on_call)
            self.db.add(rep)
            self.reps.append(rep)
        self.sales_reps = [r for r in self.reps if r.role == "sales"]
        self.on_call = next(r for r in self.reps if r.is_on_call)

    def build_lead(self, created_at: datetime, forced_status: str | None = None, emergency=None) -> Lead:
        rng = self.rng
        source = rng.choices(list(SOURCE_WEIGHTS), list(SOURCE_WEIGHTS.values()))[0]
        # Phone leads (voicemail/logged calls) sometimes have no email -> callback list.
        with_email = not (source == "phone" and rng.random() < 0.7)
        contact = self.make_contact(with_email)

        if emergency is None:
            emergency = rng.random() < 0.10
        if emergency:
            service, message = rng.choice(EMERGENCIES)
            urgency = "emergency"
        else:
            service = rng.choice(list(SERVICES))
            message = rng.choice(SERVICES[service][0])
            urgency = rng.choices(["high", "normal", "low"], [20, 55, 25])[0]
            if urgency == "high":
                message += " " + rng.choice(HIGH_URGENCY_PHRASES)

        if source == "phone":
            message = "Voicemail transcript: " + message
        elif source == "email":
            message = f"Subject: {service.replace('_', ' ').title()} inquiry\n\n" + message
        elif source == "facebook":
            message = "Facebook Lead Ad form. " + message

        age = self.now - created_at
        status = forced_status or ("new" if emergency and age < timedelta(hours=6) else self.pick_status(age))
        if status == "new":
            # An untouched lead has only just arrived, so the pipeline's reply time looks realistic.
            created_at = self.now - timedelta(minutes=rng.randint(1, 25))
        lead = Lead(
            contact=contact, source=source, message=message, status=status,
            created_at=created_at, booking_token=new_token(),
        )
        self.db.add(lead)

        # "new" leads are untouched: no reply, no tags, no owner. They wait for the pipeline
        # (dashboard button "Process new leads"), which is the Phase 2 demo.
        if status != "new":
            # --- first response ---
            if contact.email:
                lead.first_response_at = created_at + timedelta(seconds=rng.randint(18, 58))
                self.log(lead, "email_sent", "Instant reply sent with booking link.", lead.first_response_at)
            else:
                lead.first_response_at = created_at + timedelta(minutes=rng.randint(20, 240))
                self.log(lead, "call", "Callback made (no email on file).", lead.first_response_at)

            # --- qualification + assignment ---
            lead.service_type = service
            lead.urgency = urgency
            lead.is_emergency = emergency
            lead.availability_note = rng.choice(AVAILABILITY)
            lead.qualified_at = created_at + timedelta(minutes=rng.randint(1, 15))
            lead.qualification_source = "seed"
            lead.in_service_area = True
            lead.assigned_rep = self.on_call if emergency else self.next_sales_rep()
            self.log(lead, "assignment", f"Assigned to {lead.assigned_rep.name}.", lead.qualified_at)

            if contact.email:
                msg = emailtemplates.instant_reply(lead, urgent=emergency)
                self.db.add(Email(
                    lead=lead, kind="instant_reply", to_email=msg.to, subject=msg.subject,
                    body_text=msg.text, body_html=msg.html, status="sent", provider="outbox",
                    created_at=lead.first_response_at, sent_at=lead.first_response_at,
                ))
            if emergency:
                lead.emergency_alerted_at = lead.qualified_at + timedelta(seconds=10)
                lead.acknowledged_at = lead.emergency_alerted_at + timedelta(minutes=rng.randint(1, 4))
                lead.acknowledged_by = lead.assigned_rep.name
                self.log(lead, "note", f"Emergency alert emailed to {lead.assigned_rep.name}.", lead.emergency_alerted_at)
                self.log(lead, "note", f"Emergency acknowledged by {lead.acknowledged_by}.", lead.acknowledged_at)

        # --- appointment / estimate / job timeline ---
        low, high = SERVICES[service][1]
        if status in ("booked", "estimate_sent", "won", "completed"):
            lead.appointment_at = (created_at + timedelta(days=rng.randint(1, 5), hours=rng.randint(1, 6))).replace(
                minute=0, second=0, microsecond=0
            )
        if status in ("estimate_sent", "won", "completed"):
            lead.estimate_amount = Decimal(rng.randrange(low, high + 1, 5))
            lead.estimate_sent_at = lead.appointment_at + timedelta(hours=rng.randint(3, 40))
            if lead.estimate_sent_at > self.now:  # appointment hasn't happened yet
                lead.estimate_sent_at = None
                lead.estimate_amount = None
                lead.status = status = "booked"
                lead.appointment_at = self.future_slot()
        if status == "estimate_sent":
            self.log(lead, "estimate", f"Estimate for ${lead.estimate_amount:,.0f} sent.", lead.estimate_sent_at)
        if status in ("won", "completed"):
            self.log(lead, "estimate", f"Estimate for ${lead.estimate_amount:,.0f} accepted.", lead.estimate_sent_at + timedelta(days=1))
        if status == "completed":
            lead.completed_at = lead.estimate_sent_at + timedelta(days=rng.randint(3, 12))
            if lead.completed_at > self.now:
                lead.completed_at = None
                lead.status = status = "won"
            else:
                self.log(lead, "job", "Job completed.", lead.completed_at)
        if status == "lost":
            self.log(lead, "note", rng.choice(["Went with another company.", "Decided to postpone the work.", "Price was above budget."]), created_at + timedelta(days=rng.randint(2, 9)))

        if lead.appointment_at:
            if lead.status == "booked" and lead.appointment_at <= self.now:
                lead.appointment_at = self.future_slot()  # a "booked" lead has a visit still ahead of it
            upcoming = lead.appointment_at > self.now
            booked_at = min(created_at + timedelta(hours=2), self.now - timedelta(minutes=1))
            self.db.add(Appointment(
                lead=lead, starts_at=lead.appointment_at,
                ends_at=lead.appointment_at + timedelta(minutes=settings.booking_slot_minutes),
                status="scheduled" if upcoming else "completed", created_at=booked_at,
                reminder_24h_sent_at=None if upcoming else lead.appointment_at - timedelta(hours=24),
                reminder_2h_sent_at=None if upcoming else lead.appointment_at - timedelta(hours=2),
            ))
            local = lead.appointment_at.astimezone(ZoneInfo(settings.timezone))
            self.log(lead, "appointment", f"Appointment booked for {local:%b %d, %I:%M %p}.", booked_at)
        return lead

    def build_past_customer(self) -> None:
        """Completed jobs from long ago: the pool for seasonal reactivation campaigns."""
        rng = self.rng
        created_at = self.now - timedelta(days=rng.randint(150, 330), hours=rng.randint(0, 20))
        lead = self.build_lead(created_at, forced_status="completed", emergency=False)
        if lead.status != "completed":  # timeline guard downgraded it; force a clean record
            lead.status = "completed"
            lead.completed_at = created_at + timedelta(days=rng.randint(5, 14))


def _ensure_user(db, email: str, name: str, password: str, role: str) -> None:
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        db.add(User(email=email, full_name=name, password_hash=hash_password(password), role=role))
    else:
        user.full_name, user.password_hash, user.role = name, hash_password(password), role


def seed(reset: bool = False) -> None:
    upgrade()
    with SessionLocal() as db:
        existing = db.scalar(select(func.count()).select_from(Lead)) or 0
        if existing and not reset:
            print(f"Leads table already has {existing} rows. Use --reset to wipe and reseed.")
            return
        if reset:
            for model in (Appointment, Email, Activity, Lead, Contact, Rep, Campaign):
                db.execute(delete(model))
            db.commit()

        b = Builder(db)
        b.build_reps()

        # Recent leads spread over the last ~75 days, plus a cluster of very recent ones.
        for i in range(NUM_RECENT_LEADS):
            if i < 10:
                created_at = b.now - timedelta(hours=b.rng.randint(1, 60), minutes=b.rng.randint(0, 59))
            else:
                created_at = b.now - timedelta(days=b.rng.uniform(3, 75))
            b.build_lead(created_at)
        # Guarantee a visible emergency in the newest, still-unqualified leads.
        b.build_lead(b.now - timedelta(minutes=7), forced_status="new", emergency=True)

        for _ in range(NUM_PAST_CUSTOMERS):
            b.build_past_customer()

        _ensure_user(db, DEMO_USER_EMAIL, "Demo Admin" if DEMO_USER_ROLE == "admin" else "Demo User", DEMO_USER_PASSWORD, DEMO_USER_ROLE)
        # A private admin for whoever runs a hosted demo, where sign-up is closed.
        if os.environ.get("ADMIN_EMAIL") and os.environ.get("ADMIN_PASSWORD"):
            _ensure_user(db, os.environ["ADMIN_EMAIL"].lower(), "Administrator", os.environ["ADMIN_PASSWORD"], "admin")
        db.commit()

        # Two past customers have opted out, so the seasonal campaign visibly skips them.
        opted_out = db.scalars(
            select(Contact).join(Lead, Lead.contact_id == Contact.id).where(Lead.status == "completed", Contact.email.is_not(None)).limit(2)
        ).all()
        for contact in opted_out:
            contact.unsubscribed_at = b.now - timedelta(days=30)
        db.commit()

        total = db.scalar(select(func.count()).select_from(Lead))
        print(f"Seeded {total} leads, {len(b.reps)} reps and demo user {DEMO_USER_EMAIL}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed dummy HVAC lead data.")
    parser.add_argument("--reset", action="store_true", help="wipe existing leads/contacts/reps first")
    seed(parser.parse_args().reset)
