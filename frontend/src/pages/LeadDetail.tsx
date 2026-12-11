import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api } from '../api'
import { Page } from '../components'
import {
  SERVICE_LABELS,
  SOURCE_LABELS,
  STATUS_LABELS,
  URGENCY_LABELS,
  dateTime,
  emailKind,
  formatPhone,
  label,
  money,
} from '../format'
import type { LeadDetail as LeadDetailType } from '../types'

function Field({ name, children }: { name: string; children: React.ReactNode }) {
  return (
    <div className="field">
      <dt>{name}</dt>
      <dd>{children}</dd>
    </div>
  )
}

export default function LeadDetail() {
  const { id } = useParams()
  const [lead, setLead] = useState<LeadDetailType | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [acking, setAcking] = useState(false)
  const [acting, setActing] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [amount, setAmount] = useState('')
  const [syncing, setSyncing] = useState(false)
  const [syncError, setSyncError] = useState<string | null>(null)

  async function act(call: () => Promise<LeadDetailType>) {
    setActing(true)
    setActionError(null)
    try {
      setLead(await call())
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'That did not work')
    } finally {
      setActing(false)
    }
  }

  async function syncCrm() {
    setSyncing(true)
    setSyncError(null)
    try {
      setLead(await api.syncLeadToCrm(Number(id)))
    } catch (e) {
      setSyncError(e instanceof Error ? e.message : 'Sync failed')
    } finally {
      setSyncing(false)
    }
  }

  async function acknowledge() {
    setAcking(true)
    try {
      setLead(await api.acknowledge(Number(id)))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not acknowledge')
    } finally {
      setAcking(false)
    }
  }

  useEffect(() => {
    let cancelled = false
    api
      .lead(Number(id))
      .then((l) => !cancelled && setLead(l))
      .catch((e) => !cancelled && setError(e.message))
    return () => {
      cancelled = true
    }
  }, [id])

  if (error) return <div className="wrap-page page-body"><div className="error" role="alert">{error}</div></div>
  if (!lead) return <div className="wrap-page page-body"><p className="muted">Loading…</p></div>

  const c = lead.contact
  return (
    <Page
      eyebrow={`${label(SOURCE_LABELS, lead.source)} · received ${dateTime(lead.created_at)}`}
      title={c.full_name}
      actions={
        <>
          {lead.is_emergency && <span className="pill urgency-emergency">Emergency</span>}
          <span className={`pill status-${lead.status}`}>{label(STATUS_LABELS, lead.status)}</span>
        </>
      }
    >
      <Link to="/" className="back">← Back to dashboard</Link>

      {lead.is_emergency && (
        <section className={`card alert ${lead.acknowledged_at ? 'ok' : 'danger'}`}>
          <div className="row between wrap">
            <div>
              <h2>Emergency</h2>
              <p className="small">
                Alerted {dateTime(lead.emergency_alerted_at)}.{' '}
                {lead.acknowledged_at
                  ? `Acknowledged by ${lead.acknowledged_by} at ${dateTime(lead.acknowledged_at)}.`
                  : 'Waiting for someone to acknowledge.'}{' '}
                {lead.escalated_at && `Escalated to the manager at ${dateTime(lead.escalated_at)}.`}
              </p>
            </div>
            {!lead.acknowledged_at && lead.emergency_alerted_at && (
              <button className="primary" disabled={acking} onClick={acknowledge}>Acknowledge</button>
            )}
          </div>
        </section>
      )}

      <section className="grid-2">
        <div className="card">
          <h2>Customer</h2>
          <dl>
            <Field name="Email">{c.email ?? <span className="muted">None on file (callback list)</span>}</Field>
            <Field name="Phone">{formatPhone(c.phone)}</Field>
            <Field name="Address">{c.address}, {c.city}, {c.state} {c.zip_code}</Field>
          </dl>
        </div>
        <div className="card">
          <h2>Qualification</h2>
          <dl>
            <Field name="Service">{label(SERVICE_LABELS, lead.service_type)}</Field>
            <Field name="Urgency">{label(URGENCY_LABELS, lead.urgency)}</Field>
            <Field name="Availability">{lead.availability_note ?? '—'}</Field>
            <Field name="Service area">
              {lead.in_service_area === null ? '—' : lead.in_service_area ? 'In area' : 'Outside our area'}
            </Field>
            <Field name="Qualified by">{lead.qualification_source ?? '—'}</Field>
            <Field name="Owner">{lead.assigned_rep ? `${lead.assigned_rep.name} (${lead.assigned_rep.role})` : '—'}</Field>
          </dl>
          {lead.status === 'new' && <p className="muted small">Not qualified yet. The qualification step fills this in.</p>}
        </div>
      </section>

      <section className="card">
        <h2>Emails sent</h2>
        {lead.emails.length === 0 ? (
          <p className="muted">
            {lead.contact.email ? 'No emails sent yet.' : 'No email on file, so this lead is on the callback list.'}
          </p>
        ) : (
          <div className="emails">
            {lead.emails.map((e) => (
              <details key={e.id}>
                <summary>
                  <span className="pill">{emailKind(e.kind)}</span> {e.subject}
                  <span className="muted small"> · to {e.to_email} · {e.status} {dateTime(e.sent_at ?? e.created_at)}</span>
                </summary>
                <pre>{e.body_text}</pre>
                {e.error && <p className="error">{e.error}</p>}
              </details>
            ))}
          </div>
        )}
        <p className="muted small">
          Booking link in the reply: <a href={lead.booking_url} target="_blank" rel="noreferrer"><code>{lead.booking_url}</code></a>
        </p>
      </section>

      <section className="card">
        <h2>Job status</h2>
        <p className="muted small">
          These buttons stand in for a field-service system. Each one updates the lead and moves its deal in HubSpot.
        </p>
        <div className="row wrap">
          <input
            type="number"
            min="1"
            step="1"
            placeholder="Estimate amount ($)"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            aria-label="Estimate amount in dollars"
          />
          <button disabled={acting || !Number(amount)} onClick={() => act(() => api.estimateSent(lead.id, Number(amount)))}>
            Estimate sent
          </button>
          <button
            className="primary"
            disabled={acting || !['booked', 'estimate_sent', 'won'].includes(lead.status)}
            onClick={() => act(() => api.jobCompleted(lead.id))}
          >
            Job completed
          </button>
          <button disabled={acting || !!lead.customer_replied_at} onClick={() => act(() => api.customerReplied(lead.id))}>
            {lead.customer_replied_at ? 'Customer replied (logged)' : 'Customer replied'}
          </button>
        </div>
        {actionError && <p className="error small">{actionError}</p>}
        <p className="small">
          {c.unsubscribed_at ? (
            <><span className="pill appt-cancelled">Unsubscribed</span> {dateTime(c.unsubscribed_at)}: no follow-up, campaign or review emails will be sent.</>
          ) : lead.next_followup ? (
            <>Next automatic email: <strong>{lead.next_followup.label}</strong>, due {dateTime(lead.next_followup.due_at)}.</>
          ) : (
            <span className="muted">No automatic follow-up is scheduled for this lead.</span>
          )}
        </p>
      </section>

      <section className="card">
        <div className="row between wrap">
          <div>
            <h2>CRM (HubSpot)</h2>
            <p className="small">
              {lead.crm_sync_status === 'ok' && (
                <>
                  <span className="pill appt-completed">Synced</span> {dateTime(lead.crm_synced_at)}
                  {lead.crm_url && <> · <a href={lead.crm_url} target="_blank" rel="noreferrer">Open deal in HubSpot</a></>}
                  {!lead.crm_url && lead.crm_deal_id && <span className="muted"> · deal {lead.crm_deal_id}</span>}
                </>
              )}
              {lead.crm_sync_status === 'failed' && (
                <>
                  <span className="pill appt-cancelled">Failed</span> after {lead.crm_sync_attempts} attempt
                  {lead.crm_sync_attempts === 1 ? '' : 's'}. {lead.crm_sync_attempts < 5 ? 'Retrying automatically.' : 'Gave up retrying.'}
                </>
              )}
              {!lead.crm_sync_status && <span className="muted">Not synced yet.</span>}
            </p>
            {lead.crm_sync_error && <p className="error small">{lead.crm_sync_error}</p>}
            {syncError && <p className="error small">{syncError}</p>}
          </div>
          <button disabled={syncing} onClick={syncCrm}>{syncing ? 'Syncing…' : 'Sync now'}</button>
        </div>
      </section>

      <section className="card">
        <h2>Inquiry</h2>
        <p className="muted small">{label(SOURCE_LABELS, lead.source)} · received {dateTime(lead.created_at)}</p>
        <blockquote>{lead.message}</blockquote>
      </section>

      <section className="grid-2">
        <div className="card">
          <h2>Appointment &amp; estimate</h2>
          <dl>
            <Field name="Appointment">
              {lead.appointments.length === 0 ? (
                '—'
              ) : (
                <ul className="plain">
                  {lead.appointments.map((a) => (
                    <li key={a.id}>
                      {dateTime(a.starts_at)} <span className={`pill appt-${a.status}`}>{a.status}</span>
                      {a.calendar_event_url && <> · <a href={a.calendar_event_url} target="_blank" rel="noreferrer">Google Calendar</a></>}
                      {a.status === 'scheduled' && (
                        <div className="muted small">
                          Reminders: 24h {a.reminder_24h_sent_at ? 'sent' : 'pending'}, 2h {a.reminder_2h_sent_at ? 'sent' : 'pending'}
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </Field>
            <Field name="Estimate">{money(lead.estimate_amount)}</Field>
            <Field name="Estimate sent">{dateTime(lead.estimate_sent_at)}</Field>
            <Field name="Job completed">{dateTime(lead.completed_at)}</Field>
          </dl>
        </div>
        <div className="card">
          <h2>Timeline</h2>
          {lead.activities.length === 0 ? (
            <p className="muted">No activity yet.</p>
          ) : (
            <ol className="timeline">
              {lead.activities.map((a) => (
                <li key={a.id}>
                  <span className="muted small">{dateTime(a.created_at)}</span>
                  <span>{a.body}</span>
                </li>
              ))}
            </ol>
          )}
        </div>
      </section>
    </Page>
  )
}
