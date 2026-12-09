from datetime import datetime
from decimal import Decimal

from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---- auth ----
class SignupIn(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=128)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class UserOut(ORM):
    id: int
    email: str
    full_name: str
    role: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# ---- leads ----
class RepOut(ORM):
    id: int
    name: str
    role: str
    is_on_call: bool


class ContactOut(ORM):
    id: int
    first_name: str
    last_name: str
    full_name: str
    email: str | None
    phone: str | None
    address: str | None
    city: str | None
    state: str | None
    zip_code: str | None
    unsubscribed_at: datetime | None


class ActivityOut(ORM):
    id: int
    type: str
    body: str
    created_at: datetime


class EmailOut(ORM):
    id: int
    kind: str
    to_email: str
    subject: str
    body_text: str
    status: str
    provider: str | None
    error: str | None
    created_at: datetime
    sent_at: datetime | None


class AppointmentOut(ORM):
    id: int
    starts_at: datetime
    ends_at: datetime
    status: str
    calendar_provider: str | None
    calendar_event_url: str | None
    reminder_24h_sent_at: datetime | None
    reminder_2h_sent_at: datetime | None


class LeadOut(ORM):
    id: int
    source: str
    message: str
    service_type: str | None
    urgency: str | None
    is_emergency: bool
    availability_note: str | None
    status: str
    first_response_at: datetime | None
    appointment_at: datetime | None
    estimate_amount: Decimal | None
    estimate_sent_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    qualification_source: str | None
    in_service_area: bool | None
    emergency_alerted_at: datetime | None
    acknowledged_at: datetime | None
    acknowledged_by: str | None
    escalated_at: datetime | None
    crm_sync_status: str | None
    crm_synced_at: datetime | None
    contact: ContactOut
    assigned_rep: RepOut | None


class NextFollowup(BaseModel):
    label: str
    due_at: datetime


class EstimateIn(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=10, decimal_places=2)


class SeasonIn(BaseModel):
    season: Literal["spring", "fall"]
    year: int | None = None


class CampaignOut(ORM):
    id: int
    key: str
    season: str
    name: str
    status: str
    sent_count: int
    remaining: int = 0
    created_by: str | None
    created_at: datetime
    completed_at: datetime | None


class CampaignPreview(BaseModel):
    season: str
    name: str
    eligible: int
    already_started: bool


class FollowupRun(BaseModel):
    nurture: int
    estimate_followup: int
    review_request: int
    campaign: int


class UnsubscribeInfo(BaseModel):
    first_name: str
    company_name: str
    unsubscribed: bool


class LeadDetail(LeadOut):
    booking_url: str
    crm_deal_id: str | None
    crm_url: str | None
    crm_sync_error: str | None
    crm_sync_attempts: int
    customer_replied_at: datetime | None
    next_followup: "NextFollowup | None" = None
    activities: list[ActivityOut]
    emails: list[EmailOut]
    appointments: list[AppointmentOut]


class LeadIntake(BaseModel):
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=30)
    address: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=80)
    state: str | None = Field(default=None, max_length=2)
    zip_code: str | None = Field(default=None, max_length=10)
    message: str = Field(min_length=1, max_length=4000)
    source: Literal["website", "facebook", "email", "phone"] = "website"

    @model_validator(mode="after")
    def need_a_way_to_reach_them(self):
        if not self.email and not (self.phone and any(ch.isdigit() for ch in self.phone)):
            raise ValueError("Provide an email or a phone number")
        return self


class DemoLeadIn(BaseModel):
    emergency: bool = False
    no_email: bool = False
    returning_customer: bool = False


class IntakeResult(BaseModel):
    lead: LeadDetail
    contact_was_existing: bool


class ProcessResult(BaseModel):
    processed: int


class CrmStatus(BaseModel):
    provider: str  # none | mock | hubspot
    connected: bool
    synced: int
    failed: int
    pending: int


class CrmQueued(BaseModel):
    queued: int


class LeadPage(BaseModel):
    items: list[LeadOut]
    total: int
    limit: int
    offset: int


# ---- dashboard ----
class WeeklyPoint(BaseModel):
    week_start: str
    leads: int
    booked: int


class Summary(BaseModel):
    period_days: int
    total_leads: int
    new_leads: int
    emergency_leads: int
    unacknowledged_emergencies: int
    booked_appointments: int
    conversion_rate: float  # 0..1, won + completed over total
    open_estimates: int
    open_estimates_value: Decimal
    median_first_response_seconds: float | None
    callback_list: int  # leads with no email, waiting on a phone call
    by_source: dict[str, int]
    by_status: dict[str, int]
    weekly: list[WeeklyPoint]


# ---- public booking page ----
class BookingAppointment(ORM):
    starts_at: datetime
    ends_at: datetime


class BookingInfo(BaseModel):
    first_name: str
    company_name: str
    timezone: str
    slot_minutes: int
    appointment: BookingAppointment | None


class SlotDay(BaseModel):
    date: str  # local date, YYYY-MM-DD
    slots: list[datetime]


class SlotsOut(BaseModel):
    timezone: str
    days: list[SlotDay]


class BookIn(BaseModel):
    starts_at: datetime


LeadDetail.model_rebuild()


# ---- Phase 6: board, estimates, callbacks, errors, settings ----
class BoardCard(BaseModel):
    id: int
    customer: str
    city: str | None
    service_type: str | None
    urgency: str | None
    is_emergency: bool
    source: str
    created_at: datetime
    appointment_at: datetime | None
    estimate_amount: Decimal | None
    rep_name: str | None


class BoardColumn(BaseModel):
    stage: str  # new | contacted | qualified | booked | estimate_sent | done | lost
    total: int
    value: Decimal  # sum of estimate amounts
    cards: list[BoardCard]


class Board(BaseModel):
    columns: list[BoardColumn]
    card_limit: int


class EstimateRow(BaseModel):
    lead_id: int
    customer: str
    phone: str | None
    email: str | None
    service_type: str | None
    amount: Decimal | None
    sent_at: datetime
    days_open: int
    rep_name: str | None
    follow_up: str  # plain-language follow-up status
    follow_up_tone: Literal["ok", "warn", "stopped"]
    next_due_at: datetime | None
    follow_ups_sent: int
    customer_replied: bool


class EstimateList(BaseModel):
    items: list[EstimateRow]
    total_value: Decimal


class CallbackRow(BaseModel):
    lead_id: int
    customer: str
    phone: str | None
    city: str | None
    message: str
    service_type: str | None
    urgency: str | None
    is_emergency: bool
    created_at: datetime
    rep_name: str | None


class EmergencyRow(BaseModel):
    lead_id: int
    customer: str
    city: str | None
    service_type: str | None
    created_at: datetime
    alerted_at: datetime | None
    escalated_at: datetime | None


class FailedEmail(BaseModel):
    id: int
    lead_id: int
    customer: str
    kind: str
    to_email: str
    error: str | None
    created_at: datetime
    auto_retry: bool  # the timer also retries this one on its own


class FailedSync(BaseModel):
    lead_id: int
    customer: str
    attempts: int
    error: str | None
    last_attempt_at: datetime | None
    gave_up: bool


class StuckLead(BaseModel):
    lead_id: int
    customer: str
    created_at: datetime
    error: str | None


class ErrorReport(BaseModel):
    total: int
    emails: list[FailedEmail]
    crm: list[FailedSync]
    stuck: list[StuckLead]


class RetryResult(BaseModel):
    resolved: bool
    message: str


class BusinessHoursIO(BaseModel):
    open_hour: int
    close_hour: int
    days: list[int]


class ReplyTemplateIO(BaseModel):
    greeting: str
    normal: str
    urgent: str


class OnCallIO(BaseModel):
    default_rep_id: int | None = None
    schedule: dict[int, int | None] = {}


class OnCallOut(BaseModel):
    default_rep_id: int | None
    schedule: dict[int, int | None]
    current_rep_id: int | None  # who would get an emergency alert right now


class SettingsOut(BaseModel):
    can_edit: bool
    timezone: str
    business_hours: BusinessHoursIO
    reply_template: ReplyTemplateIO
    reply_defaults: ReplyTemplateIO
    placeholders: list[str]
    on_call: OnCallOut
    reps: list[RepOut]
