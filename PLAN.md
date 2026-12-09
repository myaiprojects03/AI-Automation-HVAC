# Project Plan: HVAC Lead Automation (portfolio)

Fictional client: Summit Ridge Heating & Cooling. All data is dummy. Email only: no SMS, no voice agent, no Twilio.
Leads are already in the database, so lead capture (forms, Facebook, inbox, voicemail) is not built.

Legend: `[x]` done · `[~]` written but not verified · `[ ]` to do

## Progress at a glance

| # | Phase | Status |
|---|-------|--------|
| 0 | Scope and decisions | Done |
| 1 | Foundation (backend, data, auth, dashboard shell) | Done |
| 2 | Speed to lead (reply email, qualification, emergency alert) | Done |
| 3 | Booking (Google Calendar, confirmations, reminders) | Done |
| 4 | CRM sync (HubSpot Free) | Done |
| 5 | Follow-ups and campaigns | Done |
| 6 | Dashboard completion | Not started |
| 7 | Hardening and handover | Not started |
| 8 | Going live and deployment | Not started |

## Stack decisions (Phase 0)

| Part | Choice | Why |
|------|--------|-----|
| Backend | FastAPI, Postgres, Redis + ARQ | From the scope brief |
| Frontend | React + TypeScript (Vite) | From the scope brief |
| Email | Mailtrap sandbox (Resend free tier as the real-delivery option) | No card, nothing reaches real people |
| LLM | Gemini free tier, behind a swappable provider interface | No card, same Google account as Calendar |
| Calendar | Google Calendar | Chosen by you |
| CRM | HubSpot Free CRM, behind a CRM adapter interface | Free forever, no card, API access via private app |
| Job status | Dashboard buttons ("Estimate sent", "Job completed") that sync to HubSpot | Feasible without a real field-service system |
| Auth | Email and password signup/login, JWT, first user is admin | Simple, as requested |

---

## Phase 0: Scope and decisions: DONE
- [x] Read client requirement document and scope brief
- [x] Remove SMS, AI voice agent and Twilio from scope
- [x] Decide real vs simulated parts and pick free tools
- [x] Decide dummy-data rules (Western names, `example.*` emails, `555-01xx` phones)

## Phase 1: Foundation: DONE
- [x] Project structure: `backend/`, `frontend/`, README, `.gitignore`
- [x] Data model: users, reps, contacts (unique email/phone), leads, activities
- [x] Auth: signup, login, current user, protected endpoints
- [x] Seed script: 59 dummy leads across every stage, 5 reps, demo account, callback-list leads, past customers
- [x] API: lead inbox (search, filters, paging), lead detail with timeline, dashboard summary, reps list
- [x] Frontend: login/signup, KPI cards, weekly chart, source breakdown, lead inbox, lead detail
- [x] Docker Compose (Postgres, Redis, API, worker): run and verified in Phase 2

**Client sees:** a dashboard with dummy leads, no duplicate contacts.

## Phase 2: Speed to lead: DONE
- [x] Alembic migrations (initial schema), run by the seed script and the Docker API; Postgres verified
- [x] Email service interface with two providers: `outbox` (stored, nothing sent) and `smtp` (Mailtrap sandbox)
- [x] Instant reply email with booking link, sent first in the pipeline (well under 60 seconds)
- [x] Callback list for leads with no email
- [x] Duplicate prevention at intake: matches on email or phone (any phone format), reuses the contact
- [x] Qualification: Gemini with structured JSON output, plus always-on rules (fallback, and emergency safety override)
- [x] Service-area check, out-of-area leads go to the manager
- [x] Rep assignment: on-call tech for emergencies, least-loaded sales rep otherwise
- [x] Emergency alert email to the on-call person, escalation to the manager after 5 minutes, acknowledge action
- [x] Background jobs: ARQ worker with Redis (plus an inline mode for dev and tests); escalation runs every minute
- [x] Demo controls on the dashboard: simulate a lead, emergency, call with no email, repeat customer; process new leads
- [x] Lead page shows emails sent, qualification details and emergency status
- [x] 35 backend tests, passing on SQLite and Postgres; ARQ worker run end to end with Redis in Docker
- [x] Live check with a real Mailtrap inbox and Gemini key: emails delivered to the sandbox, Gemini qualified leads, a Gemini timeout fell back to the rules; added SMTP retry for Mailtrap's rate limit

**Client sees:** a new dummy lead gets a reply email, tags and an owner in seconds; an emergency triggers an alert and escalation.

## Phase 3: Booking: DONE
- [x] Appointments table and migration; the database is the source of truth for availability
- [x] Slot generation: business hours, days, minimum notice, window, capacity for overlapping visits, all configurable
- [x] Public booking page at `/book/<token>` (no login): pick a day and time, confirm, change time, cancel
- [x] Reschedule moves the same appointment (no duplicates); cancel frees the slot and reverts the lead
- [x] Calendar provider interface: no-op by default, Google Calendar via a service account when configured
- [x] A calendar outage never blocks a booking (failure is logged on the lead)
- [x] Confirmation, rescheduled and cancelled emails; 24 hour and 2 hour reminders, once each, skipped when stale
- [x] Reminder and escalation jobs run in the ARQ worker (cron) and in the inline loop
- [x] Postgres advisory lock so two people cannot take the last slot at once
- [x] Lead page shows appointments, reminder status and the Google Calendar link
- [x] Seed data: appointments for booked and past leads
- [x] 54 backend tests passing on SQLite and Postgres; booking page checked in the browser
- [x] Live check against a real Google Calendar: event created, moved on reschedule, deleted on cancel; confirmation, rescheduled and cancelled emails delivered to the Mailtrap inbox

**Client sees:** a lead books a slot from the email, the event lands on the calendar, reminders go out.

## Phase 4: CRM sync (HubSpot Free): DONE
- [x] CRM adapter interface plus a mock adapter for tests (`app/services/crm.py`)
- [x] HubSpot adapter: contacts, deals, pipeline stages, notes (verified against scripted HTTP replies)
- [x] Duplicate prevention: stored id, then email, then phone; a 409 "already exists" reply is reused; one sync at a time per contact
- [x] Sync on lead creation, qualification, assignment, booking, cancellation and acknowledgement; a periodic job also picks up anything missed
- [x] Retry and error logging: failures are saved on the lead, retried after 2, 4, 8... minutes, bad-token errors stop retrying; "Sync now" buttons on the lead page and dashboard
- [x] CRM status shown on the dashboard and on each lead
- [x] Live check against a real free HubSpot account: contact, deals at the right stages and notes created; a repeat customer reused one contact with two deals; re-syncing added nothing; leads that failed on a missing scope synced after it was fixed

**Client sees:** leads, stages, owners and notes appear in HubSpot with no duplicates.

## Phase 5: Follow-ups and campaigns: DONE
- [x] Job status actions on the lead page: "Estimate sent" (with amount), "Job completed", "Customer replied"; each writes a timeline entry and syncs the deal stage and amount to HubSpot
- [x] Nurture emails for silent leads: 3 nudges at 1, 3 and 7 days; stop when the customer replies, books (ever), opts out, or the lead is an emergency / out of area
- [x] Open-estimate follow-ups: 3 nudges at 3, 7 and 14 days after the estimate; stop on reply, completion, loss or opt-out; a revised estimate restarts the clock
- [x] Seasonal maintenance campaign (spring AC, fall furnace) to past customers: preview count, started from the dashboard, sent gradually within the limits, once per customer, each recipient gets a booking link
- [x] Google review request one day after "Job completed" (the review link is a fictional placeholder in settings)
- [x] Unsubscribe: signed link in every marketing email, public page with undo, List-Unsubscribe one-click header; service emails (confirmations, reminders, alerts) are unaffected
- [x] Send-rate limits for marketing email: per hour, per day and one per customer per 20 hours; a step more than 48 hours late ends its sequence rather than sending stale; failed sends retry hourly, three times at most
- [x] Follow-ups run in the worker (cron) and the inline loop, under a lock so two runs can't overlap; "Run follow-ups now" button and a campaigns card on the dashboard; the lead page shows the next automatic email
- [x] 104 backend tests passing on SQLite and Postgres (27 new, with time-travel for the schedules)
- [x] Live check with real Mailtrap and HubSpot: nurture, estimate follow-up and review emails delivered; the deal moved to the estimate stage with the amount, then to won; no email after opting out

**Client sees:** follow-up, reminder, review and seasonal emails run on their own.

## Phase 6: Dashboard completion: DONE
- [x] Pipeline (kanban) page: every lead by stage (new, contacted, qualified, booked, estimate sent, won/completed, lost when there are any), emergencies first, estimate value per column, cards open the lead
- [x] Open estimates page: oldest first, days open, follow-ups sent, what the automation does next (or why it stopped: customer replied, opted out, no email, all follow-ups used), "Customer replied" button
- [x] Settings page (admins edit, everyone can look): business hours and working days that drive the booking page, on-call schedule (default person plus an override per weekday) that decides who gets emergency alerts, and the instant-reply wording with a live preview (the booking link and the gas/CO safety note cannot be edited away)
- [x] Error monitor: emails that failed and were never sent, leads that did not reach HubSpot, and leads the pipeline crashed on; a Retry button for each (instant reply and emergency alert re-run the real pipeline step, others resend the stored message; opted-out customers are never re-sent marketing); items vanish once fixed; a red count on the nav
- [x] Emergency banner on every page until someone presses Acknowledge; callback list page (phone-only leads, emergencies first) with an "I called them" button that logs the call
- [x] 135 backend tests passing on SQLite and Postgres (31 new); live check in the browser: banner, acknowledge, callback list, settings save, error monitor

**Client sees:** KPIs, lead inbox, pipeline, open estimates, settings, an error monitor and an emergency banner.

## Phase 7: Hardening and handover
- [ ] Test coverage for the pipeline, dedupe and follow-up timing
- [ ] Error handling and monitoring (Sentry free tier, optional)
- [ ] User guide, technical runbook, architecture diagram
- [ ] Recorded walkthrough and portfolio write-up

**Client sees:** docs, tests and a walkthrough. The live demo itself is Phase 8.

## Phase 8: Going live and deployment
Goal: a public demo anyone can open from a link, running on free tiers, safe to share. Hosts and free limits change, so check each one's current terms before committing; the choices below are starting points, not decisions.

**Decide first**
- [ ] Pick hosting that needs no card where possible (candidates: a free web host for the API and worker, Neon or similar for Postgres, Upstash or similar for Redis, Vercel, Netlify or Cloudflare Pages for the frontend)
- [ ] Decide email in production: keep the Mailtrap sandbox (nothing reaches real people, the safe default for dummy data) or switch to real delivery with a verified sending domain
- [ ] Decide who may sign up on the public demo (see "Lock down" below)

**Production configuration**
- [ ] Production settings: strong `SECRET_KEY`, `CORS_ORIGINS` and `PUBLIC_BASE_URL` set to the real URLs, debug off
- [ ] Secrets in the host's secret store, never in the repo: Mailtrap or email key, Gemini key, HubSpot key, Google service account (stored as a secret file or variable)
- [ ] HTTPS only; frontend and API wired together (same domain or CORS), the booking links in emails point at the live URL
- [ ] Database migrations run automatically on each deploy (`alembic upgrade head`)
- [ ] API and ARQ worker deployed as separate processes (or the inline job loop if the host has no worker tier), with the escalation, reminder and CRM-retry jobs confirmed running

**Lock down the public demo**
- [ ] Close or restrict open signup so a stranger cannot become admin (first signup is admin today): seed a demo login and disable signup, or require an invite
- [ ] Rate limits on login, signup, intake and the public booking endpoints
- [ ] Demo data stays fictional; a "reset demo data" action or scheduled reseed
- [ ] Decide what the demo does with real third parties: HubSpot, Google Calendar and Gemini quotas, and a cap on emails per day

**Operate**
- [ ] CI pipeline (GitHub Actions): run the backend tests on SQLite and Postgres, build the frontend, on every push
- [ ] Automated deploy from the main branch, with a way to roll back
- [ ] Health checks and uptime monitoring (`/health`, a free uptime pinger), plus Sentry if chosen in Phase 7
- [ ] Database backups or a documented restore, and a note on free-tier limits (cold starts, database expiry, storage)
- [ ] Smoke test of the live system: sign in, simulate a lead, receive the reply email, book a slot, see the calendar event and the HubSpot deal, trigger and acknowledge an emergency

**Handover**
- [ ] Deployment runbook: how to deploy, rotate keys, redeploy, reset the demo and tear it all down
- [ ] Live URL, demo login and a short "how to try it" page added to the README and portfolio write-up

**Client sees:** a link that works, with a demo login, that behaves like the real system without touching real customers.

---

## Open items and risks
- Gemini free-tier limits change often: keep the provider swappable and cache results.
- SendGrid's free plan is reportedly gone (unverified), which is why Mailtrap is used.
- Google OAuth for Calendar needs a test-mode app; check the consent screen setup early in Phase 3.
- Mailtrap free sandbox allows about 1 email per second (handled with retries). Gemini model names change; the default is `gemini-3.1-flash-lite`.
- There is no inbound mailbox, so "the customer replied" is a button staff press; it stops the automatic follow-ups.
- The seasonal campaign was verified in tests but not sent live (it would email every past customer in the Mailtrap sandbox). Starting it from the dashboard sends up to the daily cap (25) per day.
- Campaign emails create a new lead (source "campaign") per recipient so the booking link works; these count in the lead totals.
- Staff cannot yet book on behalf of a customer (for example from the callback list); they can open the lead's booking link.
- Availability is based on our own appointments, not on other events in the Google Calendar.
- Settings are shared by the whole office and saved in the database; only admins can change them, and with open signup only the first account is an admin.
- The pipeline board is read-only: statuses change through the booking page and the job buttons, not by dragging cards.
- The error monitor only sees failures the app recorded (a failed email, a failed CRM sync, a pipeline job that raised). A job lost before it ran (for example a crashed worker) is not detected.
- Open signup makes the first account an admin. Fine on localhost, must be locked down before anything is public (Phase 8).
- Free hosting tiers may sleep when idle, expire databases or need a card; check each one before relying on it (Phase 8).
