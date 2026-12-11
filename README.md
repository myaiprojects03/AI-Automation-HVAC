# HVAC Lead Automation (portfolio project)

A lead follow-up and CRM automation system for a fictional HVAC company, **Summit Ridge Heating & Cooling**.
It starts once a lead is in the system: capturing leads from web forms, ads, email or voicemail is out of scope.
This is a portfolio build: **all customers, leads, phone numbers and emails are fictional** (Western names from Faker,
`example.*` email domains, and `555-01xx` phone numbers). No SMS or voice; everything goes by email.

See [PLAN.md](PLAN.md) for the phase-by-phase plan and what is done.

## Status

Phases 0 to 6 are done: foundation, speed to lead, booking, HubSpot sync, follow-ups and campaigns, and the finished dashboard (pipeline, open estimates, settings, error monitor, emergency banner, callback list).

What works today:
- A new inquiry (API call, or the dashboard's "Simulate" buttons) is matched to an existing contact by email or phone,
  or creates one, so there are no duplicates.
- An instant reply email with a booking link goes out first. Leads with no email go on a callback list.
- The message is qualified (service, urgency, availability, service area) by Gemini when a key is set, plus plain
  rules that are always on. The rules are the fallback if the LLM fails and override it if it misses an emergency.
- Leads are assigned: emergencies to the on-call technician, out-of-area leads to the manager, others to the sales
  rep with the fewest open leads.
- Emergencies email the on-call person. If nobody acknowledges within 5 minutes, the manager is emailed.
- Every email is stored and viewable on the lead page.
- The booking link in the reply email opens a public page (`/book/<token>`, no login) where the customer picks a
  time from open slots (business hours, a minimum notice, and a capacity limit for overlapping visits). They can
  reschedule or cancel from the same link.
- Booking saves an appointment, mirrors it to Google Calendar when configured, moves the lead to "booked", and
  emails a confirmation. Reminders go out 24 hours and 2 hours before the visit, once each, and are skipped if the
  appointment was booked after that point.
- A calendar outage never blocks a booking: the appointment is saved and the failure is noted on the lead.
- Staff mark job status on the lead page ("Estimate sent" with an amount, "Job completed", "Customer replied"); the
  deal stage and amount follow in HubSpot.
- Automatic emails: nurture nudges for silent leads (1, 3, 7 days), open-estimate follow-ups (3, 7, 14 days) and a
  Google review request a day after a job is completed. A seasonal maintenance campaign (spring AC, fall furnace)
  goes to past customers from the dashboard, gradually. Every marketing email has an unsubscribe link; opted-out
  customers get no more of them (booking confirmations and reminders still go out). Marketing email is rate
  limited per hour, per day and per customer, and a step that is more than 48 hours late is dropped, not sent stale.
  Set `FOLLOWUPS_ENABLED=false` to switch the automatic emails off.
- With a HubSpot token set, every lead is synced as a contact plus a deal whose stage follows the lead status
  (new, qualified, booked, estimate sent, won, lost). Each timeline entry becomes a note on the contact and deal.
  Repeat customers match the existing HubSpot contact (stored id, then email, then phone), so there are no
  duplicates. A CRM outage never blocks the customer flow: failures are shown on the lead and retried
  automatically (2, 4, 8... minutes), and there are "Sync now" buttons on the lead page and the dashboard.

- Office pages: **Pipeline** (kanban by stage), **Estimates** (open estimates and what happens next), **Callbacks**
  (phone-only leads, with an "I called them" button), **Errors** (failed emails, CRM syncs and pipeline runs, each with
  a Retry button) and **Settings** (business hours, on-call schedule per weekday, instant-reply wording; only admins
  can change them). A red banner on every page shows unacknowledged emergencies until someone presses Acknowledge.

Not built yet: tests and docs for handover (Phase 7) and going live (Phase 8). See PLAN.md.

## Run it locally

**Backend** (Python 3.11+). SQLite is the default, so no database setup is needed:

```powershell
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m app.seed --reset      # runs the Alembic migrations, then loads dummy data
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

API docs at http://localhost:8000/docs. Tests: `.\.venv\Scripts\python.exe -m pytest`.

**Frontend:**

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Sign in with the seeded demo account (`demo@example.com`, password in
`backend/app/seed.py`) or create your own on the signup page. The first account ever created becomes an admin.

**Try the pipeline:** on the dashboard, click "Process N new leads" (runs the pipeline on the seeded, untouched
leads), or "Simulate emergency" / "Simulate repeat customer" and open the lead to see the emails and timeline.
In the default `inline` mode there is no worker; jobs run inside the API request, and a background loop checks
for unacknowledged emergencies every 30 seconds.

## Full stack with Docker (Postgres + Redis + worker)

```powershell
docker compose up -d --build
docker compose exec api python -m app.seed --reset
```

The API runs migrations on start. Postgres is on host port **5433** (not 5432) so it never clashes with a Postgres
installed on your machine. Jobs run through Redis and the ARQ worker (`QUEUE_MODE=arq`); the worker also runs the
once-a-minute escalation check. Run the tests against Postgres with
`$env:TEST_DATABASE_URL="postgresql+psycopg://hvac:hvac@localhost:5433/hvac"`.

## Using real (free) services instead of the built-in stand-ins

Copy `backend/.env.example` to `backend/.env` and fill in only what you want:

| Service | Setting | Default without it |
|---------|---------|--------------------|
| Email | `EMAIL_PROVIDER=smtp` plus the SMTP user/password from a free Mailtrap sandbox inbox | `outbox`: emails are stored and shown in the dashboard, nothing is sent |
| Calendar | `GOOGLE_SERVICE_ACCOUNT_FILE` (a key in `backend/secrets/`) and `GOOGLE_CALENDAR_ID` | No calendar; appointments still work and are stored in the database |
| CRM | `HUBSPOT_PRIVATE_APP_TOKEN`: a service key from a free HubSpot account with scopes `crm.objects.contacts.read/write`, `crm.objects.deals.read/write`, `crm.schemas.deals.read` | No CRM; nothing is synced |
| LLM | `GEMINI_API_KEY` from Google AI Studio (free tier, no card) | Rule-based qualification only |

Never put real customer data in this project; use the Mailtrap sandbox so nothing reaches a real inbox.

Notes from the live check:
- Mailtrap's free sandbox rate-limits to about one email per second, so the SMTP provider retries with a short backoff.
- Gemini's `gemini-flash-latest` alias took close to a minute per call and the 2.5 models are closed to new keys.
  `gemini-3.1-flash-lite` answers in about 1.5 seconds and is the default. Model availability changes, so list what
  your key can use if calls start failing. A slow or failed call falls back to the rules automatically.

## Layout

```
backend/app/            FastAPI app: models, schemas, routers, services/, seed.py, worker.py
backend/app/services/   contacts (dedupe), emailing, qualification, assignment, pipeline, booking, calendar
backend/migrations/     Alembic migrations
backend/tests/          pytest suite (SQLite by default, Postgres with TEST_DATABASE_URL)
frontend/src/           React + TypeScript (Vite)
docker-compose.yml      db, redis, api, worker
```

## Known interim choices
- The dashboard aggregates in Python (fine at hundreds of rows, portable across SQLite and Postgres).
- The "first reply" KPI is a median, so a backlog of seeded leads processed by hand does not skew it.
