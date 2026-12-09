"""Shared vocabularies. Stored as plain strings in the DB for portability."""

LEAD_SOURCES = ("website", "facebook", "email", "phone", "campaign")

# Lifecycle of a lead. "booked" = appointment on the calendar,
# "estimate_sent" = open estimate awaiting a decision.
LEAD_STATUSES = (
    "new",
    "contacted",
    "qualified",
    "booked",
    "estimate_sent",
    "won",
    "completed",
    "lost",
)

URGENCIES = ("emergency", "high", "normal", "low")

SERVICE_TYPES = (
    "ac_repair",
    "furnace_repair",
    "system_install",
    "maintenance",
    "duct_cleaning",
    "thermostat",
    "air_quality",
    "other",
)

REP_ROLES = ("sales", "technician", "manager")

ACTIVITY_TYPES = ("email_sent", "call", "note", "assignment", "appointment", "estimate", "job")
