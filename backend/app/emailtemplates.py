"""Plain-Python email templates. All user-supplied text is HTML-escaped."""
from html import escape

from app.config import settings
from app.models import Lead
from app.services.emailing import Outgoing

SAFETY_NOTE = (
    "If you smell gas, see smoke, or suspect carbon monoxide, leave the home now and call 911 "
    "or your gas utility's emergency line. Do not wait for us."
)


def _wrap(title: str, paragraphs: list[str], cta: tuple[str, str] | None = None) -> str:
    body = "".join(f"<p>{p}</p>" for p in paragraphs)
    button = (
        f'<p><a href="{escape(cta[1])}" style="background:#1d5fd1;color:#fff;padding:10px 18px;'
        f'border-radius:6px;text-decoration:none;font-weight:600">{escape(cta[0])}</a></p>'
        if cta
        else ""
    )
    return (
        f'<div style="font-family:Arial,sans-serif;max-width:560px;line-height:1.5">'
        f"<h2>{escape(title)}</h2>{body}{button}"
        f'<p style="color:#667085;font-size:12px">{escape(settings.company_name)}</p></div>'
    )


def booking_url(lead: Lead) -> str:
    return f"{settings.public_base_url.rstrip('/')}/book/{lead.booking_token}"


def lead_url(lead: Lead) -> str:
    return f"{settings.public_base_url.rstrip('/')}/leads/{lead.id}"


def instant_reply(lead: Lead, urgent: bool, template: dict[str, str] | None = None) -> Outgoing:
    """`template` holds the office-editable wording (see services/app_settings.py); the booking link and the
    safety note are not editable."""
    from app.services import app_settings

    template = template or app_settings.reply_template()
    first = lead.contact.first_name
    link = booking_url(lead)
    lines = [app_settings.fill(template["greeting"], first)]
    if urgent:
        lines.append(app_settings.fill(template["urgent"], first))
        lines.append(SAFETY_NOTE)
        lines.append("If you'd also like to pick a time, you can book one here:")
        subject = "We got your urgent request"
    else:
        lines.append(app_settings.fill(template["normal"], first))
        subject = "Thanks for reaching out: pick a time for your visit"
    text = "\n\n".join(lines) + f"\n\n{link}\n\n{settings.company_name}"
    html = _wrap(subject, [escape(line) for line in lines], ("Book an appointment", link))
    return Outgoing(to=lead.contact.email or "", subject=subject, text=text, html=html)


def _lead_summary(lead: Lead) -> list[str]:
    c = lead.contact
    service = (lead.service_type or "unknown").replace("_", " ")
    return [
        f"Customer: {c.full_name}",
        f"Phone: {c.phone or 'none'}  Email: {c.email or 'none'}",
        f"Address: {c.address or ''}, {c.city or ''}, {c.state or ''} {c.zip_code or ''}",
        f"Service: {service}",
        f"Message: {lead.message}",
        f"Lead: {lead_url(lead)}",
    ]


# Mail programs show these as "high importance". Used only for the emergency emails, so the mark keeps its meaning.
HIGH_PRIORITY = {"X-Priority": "1", "Importance": "high", "Priority": "urgent"}


def emergency_alert(lead: Lead, to_email: str) -> Outgoing:
    c = lead.contact
    subject = f"EMERGENCY: {c.full_name}, {(lead.service_type or 'HVAC').replace('_', ' ')} in {c.city or 'unknown city'}"
    lines = [
        "A high-priority inquiry just came in.",
        *_lead_summary(lead),
        f"Please acknowledge in the dashboard within {settings.escalation_minutes} minutes, "
        "or the manager will be alerted.",
    ]
    return Outgoing(
        to=to_email,
        subject=subject,
        text="\n".join(lines),
        html=_wrap(subject, [escape(line) for line in lines], ("Open lead", lead_url(lead))),
        headers=dict(HIGH_PRIORITY),
    )


def escalation(lead: Lead, to_email: str, on_call_name: str | None) -> Outgoing:
    c = lead.contact
    subject = f"ESCALATION: unacknowledged emergency from {c.full_name}"
    lines = [
        f"{on_call_name or 'The on-call technician'} has not acknowledged this emergency "
        f"within {settings.escalation_minutes} minutes.",
        *_lead_summary(lead),
    ]
    return Outgoing(
        to=to_email,
        subject=subject,
        text="\n".join(lines),
        html=_wrap(subject, [escape(line) for line in lines], ("Open lead", lead_url(lead))),
        headers=dict(HIGH_PRIORITY),
    )


# ------------------------------------------------------------------ booking emails

def _when(appt) -> str:
    from zoneinfo import ZoneInfo

    local = appt.starts_at.astimezone(ZoneInfo(settings.timezone))
    return f"{local:%A, %B %d} at {local:%I:%M %p}".replace(" 0", " ") + f" {local:%Z}"


def booking_confirmation(lead: Lead, appt, rescheduled: bool) -> Outgoing:
    c = lead.contact
    where = ", ".join(p for p in [c.address, c.city, c.state] if p)
    subject = "Your appointment has been moved" if rescheduled else "Your appointment is confirmed"
    lines = [
        f"Hi {c.first_name}, " + ("your visit has been rescheduled." if rescheduled else "you're booked in."),
        f"When: {_when(appt)}",
        f"Where: {where}" if where else "Where: at your address",
        f"Need to change it? Use your booking link to pick another time or cancel: {booking_url(lead)}",
    ]
    return Outgoing(
        to=c.email or "",
        subject=subject,
        text="\n\n".join(lines),
        html=_wrap(subject, [escape(line) for line in lines[:3]], ("Change or cancel", booking_url(lead))),
    )


def booking_cancelled(lead: Lead, appt) -> Outgoing:
    c = lead.contact
    subject = "Your appointment was cancelled"
    lines = [
        f"Hi {c.first_name}, your appointment on {_when(appt)} has been cancelled.",
        f"You can book a new time whenever you like: {booking_url(lead)}",
    ]
    return Outgoing(
        to=c.email or "",
        subject=subject,
        text="\n\n".join(lines),
        html=_wrap(subject, [escape(lines[0])], ("Book a new time", booking_url(lead))),
    )


def reminder(lead: Lead, appt, hours: int) -> Outgoing:
    c = lead.contact
    soon = "in about 2 hours" if hours == 2 else "tomorrow"
    subject = f"Reminder: your appointment is {soon}"
    lines = [
        f"Hi {c.first_name}, a quick reminder that our technician is coming {soon}.",
        f"When: {_when(appt)}",
        f"Can't make it? Reschedule or cancel here: {booking_url(lead)}",
    ]
    return Outgoing(
        to=c.email or "",
        subject=subject,
        text="\n\n".join(lines),
        html=_wrap(subject, [escape(line) for line in lines[:2]], ("Reschedule or cancel", booking_url(lead))),
    )


# ------------------------------------------------------------------ marketing emails
# Every one of these carries an unsubscribe link and the List-Unsubscribe headers.

def _marketing(lead: Lead, subject: str, lines: list[str], cta: tuple[str, str] | None = None) -> Outgoing:
    from app.services import unsubscribe

    c = lead.contact
    opt_out = unsubscribe.page_url(c)
    text = "\n\n".join(lines)
    if cta:
        text += f"\n\n{cta[0]}: {cta[1]}"
    text += f"\n\n{settings.company_name}\nDon't want these emails? Unsubscribe: {opt_out}"
    html = _wrap(subject, [escape(line) for line in lines], cta).replace(
        f'<p style="color:#667085;font-size:12px">{escape(settings.company_name)}</p>',
        f'<p style="color:#667085;font-size:12px">{escape(settings.company_name)}<br>'
        f'Don\'t want these emails? <a href="{escape(opt_out)}">Unsubscribe</a></p>',
    )
    headers = {
        "List-Unsubscribe": f"<{unsubscribe.one_click_url(c)}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }
    return Outgoing(to=c.email or "", subject=subject, text=text, html=html, headers=headers)


def nurture(lead: Lead, step: int, total: int) -> Outgoing:
    first = lead.contact.first_name
    service = (lead.service_type or "heating and cooling").replace("_", " ")
    link = booking_url(lead)
    if step == 1:
        subject, opener = "Still need a hand with your system?", f"Hi {first}, we got your message about {service} and wanted to make sure you're taken care of."
    elif step < total:
        subject, opener = "Can we get you on the schedule?", f"Hi {first}, just checking in on your {service} request. Our calendar fills up quickly."
    else:
        subject, opener = "Last note from us", f"Hi {first}, this is our last reminder about your {service} request. We don't want to bother you."
    lines = [opener, "Pick a time that suits you and we'll confirm it by email. If you've already sorted it out, no need to do anything."]
    return _marketing(lead, subject, lines, ("Book an appointment", link))


def estimate_followup(lead: Lead, step: int, total: int) -> Outgoing:
    first = lead.contact.first_name
    amount = f" (${lead.estimate_amount:,.0f})" if lead.estimate_amount else ""
    if step == 1:
        subject, opener = "Any questions about your estimate?", f"Hi {first}, we sent over your estimate{amount} a few days ago. Do you have any questions about it?"
    elif step < total:
        subject, opener = "Your estimate is still open", f"Hi {first}, your estimate{amount} is still open. We're happy to walk through the options or adjust the scope."
    else:
        subject, opener = "Final check-in on your estimate", f"Hi {first}, we'll close out your estimate{amount} soon. If you'd like to go ahead or talk it over, now is a good time."
    lines = [opener, "Reply to this email or book a quick visit and we'll sort out the details."]
    return _marketing(lead, subject, lines, ("Book a visit", booking_url(lead)))


def review_request(lead: Lead) -> Outgoing:
    first = lead.contact.first_name
    subject = "How did we do?"
    lines = [
        f"Hi {first}, thanks for choosing {settings.company_name}. We hope everything is running well.",
        "If you have a minute, a short Google review helps other homeowners find us and means a lot to our team.",
    ]
    return _marketing(lead, subject, lines, ("Leave a review", settings.google_review_url))


SEASONS = {
    "spring": ("Spring AC tune-up", "Warm weather is on the way. A tune-up now means your air conditioning is ready before the first hot week, and catches small problems while they're cheap to fix."),
    "fall": ("Fall furnace check", "Before the cold sets in, a furnace check keeps your home warm and safe, and avoids a breakdown on the coldest night of the year."),
}


def seasonal(lead: Lead, season: str) -> Outgoing:
    title, pitch = SEASONS[season]
    first = lead.contact.first_name
    subject = f"{title} from {settings.company_name}"
    lines = [f"Hi {first}, it's been a while since we last visited, so here's a seasonal reminder.", pitch, "Pick a time that works for you:"]
    return _marketing(lead, subject, lines, ("Book a tune-up", booking_url(lead)))
