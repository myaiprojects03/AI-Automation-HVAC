import secrets
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.config import settings
from app.db import Base, UTCDateTime, utcnow


def new_token() -> str:
    return secrets.token_urlsafe(24)


class User(Base):
    """Dashboard login. The first account to sign up becomes an admin."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="user")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Rep(Base):
    """Sales rep, technician or manager that leads get assigned to."""

    __tablename__ = "reps"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(255), unique=True)
    role: Mapped[str] = mapped_column(String(20))
    is_on_call: Mapped[bool] = mapped_column(Boolean, default=False)


class Contact(Base):
    """One row per real person. Email and phone are unique so a repeat
    inquiry attaches to the existing contact instead of creating a duplicate."""

    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    first_name: Mapped[str] = mapped_column(String(80))
    last_name: Mapped[str] = mapped_column(String(80))
    email: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    phone: Mapped[str | None] = mapped_column(String(20), unique=True, nullable=True)
    address: Mapped[str | None] = mapped_column(String(200), nullable=True)
    city: Mapped[str | None] = mapped_column(String(80), nullable=True)
    state: Mapped[str | None] = mapped_column(String(2), nullable=True)
    zip_code: Mapped[str | None] = mapped_column(String(10), nullable=True)
    crm_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # HubSpot id once synced
    # Phase 5: set when the customer opts out of marketing email (follow-ups, campaigns, review requests).
    # Booking confirmations, reminders and emergency replies are service messages and still go out.
    unsubscribed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    leads: Mapped[list["Lead"]] = relationship(back_populates="contact")

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


class Lead(Base):
    __tablename__ = "leads"
    __table_args__ = (
        Index("ix_leads_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id"), index=True)
    source: Mapped[str] = mapped_column(String(20), index=True)
    message: Mapped[str] = mapped_column(Text)

    # Filled in by the qualification step. NULL means "not qualified yet".
    service_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    urgency: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    is_emergency: Mapped[bool] = mapped_column(Boolean, default=False)
    availability_note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    qualified_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    status: Mapped[str] = mapped_column(String(20), default="new", index=True)
    assigned_rep_id: Mapped[int | None] = mapped_column(ForeignKey("reps.id"), nullable=True)

    first_response_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    appointment_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    estimate_amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    estimate_sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    crm_deal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)

    # Phase 2: qualification details
    qualification_source: Mapped[str | None] = mapped_column(String(20), nullable=True)  # gemini | rules | seed
    in_service_area: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    # Phase 2: emergency handling
    emergency_alerted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    acknowledged_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    escalated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    # Phase 5: staff log that the customer answered (we have no inbound mailbox), which stops nurture emails
    customer_replied_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    # Phase 6: set when the pipeline job crashed for this lead (cleared when it later runs through).
    # Feeds the error monitor.
    pipeline_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Phase 4: CRM sync state (the deal id lives in crm_deal_id above)
    crm_sync_status: Mapped[str | None] = mapped_column(String(10), nullable=True)  # ok | failed
    crm_synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    crm_last_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    crm_sync_attempts: Mapped[int] = mapped_column(default=0)
    crm_sync_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Phase 2: secret token in the booking link (the booking page arrives in Phase 3)
    booking_token: Mapped[str] = mapped_column(String(64), unique=True, index=True, default=new_token)

    contact: Mapped[Contact] = relationship(back_populates="leads")
    assigned_rep: Mapped[Rep | None] = relationship()
    activities: Mapped[list["Activity"]] = relationship(
        back_populates="lead", order_by="Activity.created_at", cascade="all, delete-orphan"
    )
    emails: Mapped[list["Email"]] = relationship(
        back_populates="lead", order_by="Email.created_at", cascade="all, delete-orphan"
    )

    appointments: Mapped[list["Appointment"]] = relationship(
        back_populates="lead", order_by="Appointment.starts_at", cascade="all, delete-orphan"
    )

    @property
    def crm_url(self) -> str | None:
        if self.crm_deal_id and settings.hubspot_portal_id:
            return f"https://app.hubspot.com/contacts/{settings.hubspot_portal_id}/record/0-3/{self.crm_deal_id}"
        return None

    @property
    def booking_url(self) -> str:
        return f"{settings.public_base_url.rstrip('/')}/book/{self.booking_token}"


class Activity(Base):
    """Timeline entry on a lead: emails sent, calls, notes, status changes."""

    __tablename__ = "activities"

    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"), index=True)
    type: Mapped[str] = mapped_column(String(20))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    crm_synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    lead: Mapped[Lead] = relationship(back_populates="activities")


class Appointment(Base):
    """A booked visit. The database is the source of truth for availability; the calendar
    event (Google Calendar, when configured) mirrors it."""

    __tablename__ = "appointments"

    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"), index=True)
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    ends_at: Mapped[datetime] = mapped_column(UTCDateTime)
    status: Mapped[str] = mapped_column(String(20), default="scheduled")  # scheduled | cancelled | completed
    calendar_provider: Mapped[str | None] = mapped_column(String(20), nullable=True)
    calendar_event_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    calendar_event_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    reminder_24h_sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    reminder_2h_sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    lead: Mapped[Lead] = relationship(back_populates="appointments")


class Email(Base):
    """Every outgoing email, whatever the provider. Doubles as the audit log."""

    __tablename__ = "emails"

    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))  # instant_reply | emergency_alert | escalation
    to_email: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str] = mapped_column(String(300))
    body_text: Mapped[str] = mapped_column(Text)
    body_html: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued | sent | failed
    provider: Mapped[str | None] = mapped_column(String(30), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    lead: Mapped[Lead] = relationship(back_populates="emails")


class RateHit(Base):
    """One counted request, for the rate limits. Kept in the database because hosted instances share no memory."""

    __tablename__ = "rate_hits"

    id: Mapped[int] = mapped_column(primary_key=True)
    bucket: Mapped[str] = mapped_column(String(120), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Campaign(Base):
    """A seasonal email campaign to past customers. Sent gradually, within the send-rate limits;
    each contact receives it once (the email kind equals `key`)."""

    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(30), unique=True)  # e.g. seasonal_spring_2026
    season: Mapped[str] = mapped_column(String(10))  # spring | fall
    name: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(10), default="running")  # running | done
    sent_count: Mapped[int] = mapped_column(default=0)
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class AppSetting(Base):
    """Settings the office can change from the dashboard (business hours, on-call schedule, reply text).
    One row per setting, value stored as JSON text. A missing row means "use the default"."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
