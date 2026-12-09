import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import {
  SERVICE_LABELS,
  SOURCE_LABELS,
  STATUS_LABELS,
  URGENCY_LABELS,
  dateTime,
  formatSeconds,
  label,
  money,
  timeAgo,
} from '../format'
import type { Campaign, CampaignPreview, CrmStatus, DemoLeadOptions, LeadPage, Summary } from '../types'

const PAGE_SIZE = 15

function Stat({ title, value, sub, tone }: { title: string; value: string; sub?: string; tone?: 'danger' }) {
  return (
    <div className={`card stat ${tone ?? ''}`}>
      <div className="stat-title">{title}</div>
      <div className="stat-value">{value}</div>
      {sub && <div className="stat-sub">{sub}</div>}
    </div>
  )
}

function WeeklyChart({ data }: { data: Summary['weekly'] }) {
  const max = Math.max(1, ...data.map((d) => d.leads))
  return (
    <div className="card">
      <h2>Leads per week</h2>
      <div className="bars" role="img" aria-label="Leads and booked appointments per week for the last 8 weeks">
        {data.map((d) => (
          <div className="bar-col" key={d.week_start} title={`Week of ${d.week_start}: ${d.leads} leads, ${d.booked} booked`}>
            <div className="bar-track">
              <div className="bar leads" style={{ height: `${(d.leads / max) * 100}%` }} />
              <div className="bar booked" style={{ height: `${(d.booked / max) * 100}%` }} />
            </div>
            <div className="bar-label">{d.week_start.slice(5)}</div>
          </div>
        ))}
      </div>
      <div className="legend">
        <span><i className="dot leads" /> Leads</span>
        <span><i className="dot booked" /> Booked</span>
      </div>
    </div>
  )
}

export default function Dashboard() {
  const [days, setDays] = useState(30)
  const [summary, setSummary] = useState<Summary | null>(null)
  const [page, setPage] = useState<LeadPage | null>(null)
  const [error, setError] = useState<string | null>(null)

  const [q, setQ] = useState('')
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const [urgency, setUrgency] = useState('')
  const [source, setSource] = useState('')
  const [offset, setOffset] = useState(0)

  const [refreshKey, setRefreshKey] = useState(0)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [crm, setCrm] = useState<CrmStatus | null>(null)
  const [campaigns, setCampaigns] = useState<Campaign[]>([])
  const [previews, setPreviews] = useState<CampaignPreview[]>([])

  async function run(action: () => Promise<string>) {
    setBusy(true)
    setError(null)
    try {
      setNotice(await action())
      setOffset(0)
      setRefreshKey((k) => k + 1)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Something went wrong')
    } finally {
      setBusy(false)
    }
  }

  const simulate = (opts: DemoLeadOptions, what: string) =>
    run(async () => {
      const res = await api.simulateLead(opts)
      const l = res.lead
      return `${what}: ${l.contact.full_name} was ${res.contact_was_existing ? 'matched to an existing contact (no duplicate created)' : 'added'}, ` +
        `${l.emails.some((e) => e.kind === 'instant_reply') ? 'replied to by email, ' : 'no email on file (callback list), '}` +
        `tagged ${label(SERVICE_LABELS, l.service_type)} / ${label(URGENCY_LABELS, l.urgency)}` +
        (l.assigned_rep ? ` and assigned to ${l.assigned_rep.name}.` : '.')
    })

  const syncCrm = () =>
    run(async () => {
      const { queued } = await api.crmSyncAll()
      return `Queued ${queued} lead${queued === 1 ? '' : 's'} for HubSpot. Refresh in a few seconds to see the counts move.`
    })

  const runFollowups = () =>
    run(async () => {
      const r = await api.runFollowups()
      const total = r.nurture + r.estimate_followup + r.review_request + r.campaign
      return total
        ? `Sent ${r.nurture} nurture, ${r.estimate_followup} estimate follow-up, ${r.review_request} review request and ${r.campaign} campaign email${total === 1 ? '' : 's'}.`
        : 'Nothing is due right now. Follow-ups wait for their delay and respect the send limits.'
    })

  const startCampaign = (season: string) =>
    run(async () => {
      const c = await api.startCampaign(season)
      return `Started "${c.name}". It reaches ${c.remaining} customer${c.remaining === 1 ? '' : 's'}, sent gradually within the send limits.`
    })

  const processNew = () =>
    run(async () => {
      const { processed } = await api.processNew()
      return `Ran the pipeline on ${processed} new lead${processed === 1 ? '' : 's'}.`
    })

  // Debounce the search box so we don't fire a request per keystroke.
  useEffect(() => {
    const t = setTimeout(() => {
      setQuery(q)
      setOffset(0)
    }, 300)
    return () => clearTimeout(t)
  }, [q])

  useEffect(() => {
    let cancelled = false
    api.summary(days).then((s) => !cancelled && setSummary(s)).catch((e) => !cancelled && setError(e.message))
    api.crmStatus().then((c) => !cancelled && setCrm(c)).catch(() => {})
    api.campaigns().then((c) => !cancelled && setCampaigns(c)).catch(() => {})
    Promise.all([api.campaignPreview('spring'), api.campaignPreview('fall')])
      .then((p) => !cancelled && setPreviews(p))
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [days, refreshKey])

  useEffect(() => {
    let cancelled = false
    api
      .leads({ q: query, status, urgency, source, limit: PAGE_SIZE, offset })
      .then((p) => !cancelled && setPage(p))
      .catch((e) => !cancelled && setError(e.message))
    return () => {
      cancelled = true
    }
  }, [query, status, urgency, source, offset, refreshKey])

  const filter = (setter: (v: string) => void) => (e: React.ChangeEvent<HTMLSelectElement>) => {
    setter(e.target.value)
    setOffset(0)
  }

  return (
    <>
      <div className="row between">
        <h1>Lead dashboard</h1>
        <label className="inline">
          Period
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            <option value={7}>Last 7 days</option>
            <option value={30}>Last 30 days</option>
            <option value={90}>Last 90 days</option>
          </select>
        </label>
      </div>

      {error && <div className="error" role="alert">{error}</div>}
      {notice && <div className="notice" role="status">{notice}</div>}

      {summary && summary.unacknowledged_emergencies > 0 && (
        <div className="error" role="alert">
          {summary.unacknowledged_emergencies} emergency lead{summary.unacknowledged_emergencies === 1 ? '' : 's'} not
          acknowledged yet. The manager is alerted after 5 minutes.
        </div>
      )}

      <section className="card">
        <div className="row between wrap">
          <div>
            <h2>Demo controls</h2>
            <p className="muted small">
              Leads are fictional. Simulate a new inquiry to watch the reply, qualification, assignment and alerts run.
            </p>
          </div>
          <div className="row wrap">
            <button disabled={busy} onClick={() => simulate({}, 'New lead')}>Simulate lead</button>
            <button disabled={busy} onClick={() => simulate({ emergency: true }, 'Emergency lead')}>Simulate emergency</button>
            <button disabled={busy} onClick={() => simulate({ no_email: true }, 'Phone lead')}>Simulate call (no email)</button>
            <button disabled={busy} onClick={() => simulate({ returning_customer: true }, 'Returning customer')}>Simulate repeat customer</button>
            <button className="primary" disabled={busy || !summary?.new_leads} onClick={processNew}>
              Process {summary?.new_leads ?? 0} new lead{summary?.new_leads === 1 ? '' : 's'}
            </button>
          </div>
        </div>
      </section>

      <section className="card">
        <div className="row between wrap">
          <div>
            <h2>Follow-ups &amp; campaigns</h2>
            <p className="muted small">
              Silent leads, open estimates and finished jobs get emails on a schedule. Seasonal campaigns go out gradually
              to past customers who haven't opted out. Marketing emails are capped per hour, per day and per customer.
            </p>
          </div>
          <button disabled={busy} onClick={runFollowups}>Run follow-ups now</button>
        </div>
        <div className="row wrap">
          {previews.map((p) => (
            <button key={p.season} disabled={busy || p.already_started || p.eligible === 0} onClick={() => startCampaign(p.season)}>
              {p.already_started ? `${p.name}: started` : `Start ${p.name} (${p.eligible} customers)`}
            </button>
          ))}
        </div>
        {campaigns.length > 0 && (
          <ul className="plain small">
            {campaigns.map((c) => (
              <li key={c.id}>
                <strong>{c.name}</strong>: {c.sent_count} sent
                {c.status === 'running' ? `, ${c.remaining} still to go` : ', finished'}
              </li>
            ))}
          </ul>
        )}
      </section>

      {crm && (
        <section className="card">
          <div className="row between wrap">
            <div>
              <h2>CRM sync</h2>
              {crm.connected ? (
                <p className="muted small">
                  {crm.provider === 'hubspot' ? 'HubSpot' : 'Mock CRM'}: {crm.synced} synced
                  {crm.failed > 0 && <>, <strong className="error-text">{crm.failed} failed</strong> (retried automatically)</>}
                  {crm.pending > 0 && <>, {crm.pending} waiting</>}.
                </p>
              ) : (
                <p className="muted small">Not connected. Add HUBSPOT_PRIVATE_APP_TOKEN to backend/.env to sync leads to HubSpot.</p>
              )}
            </div>
            {crm.connected && (
              <button disabled={busy || (crm.failed === 0 && crm.pending === 0)} onClick={syncCrm}>
                Sync {crm.failed + crm.pending} to HubSpot now
              </button>
            )}
          </div>
        </section>
      )}

      {summary && (
        <>
          <section className="stats">
            <Stat title="Leads" value={String(summary.total_leads)} sub={`${summary.new_leads} waiting for the pipeline`} />
            <Stat title="Booked appointments" value={String(summary.booked_appointments)} />
            <Stat title="Conversion rate" value={`${(summary.conversion_rate * 100).toFixed(0)}%`} sub="won + completed" />
            <Stat
              title="Open estimates"
              value={String(summary.open_estimates)}
              sub={money(summary.open_estimates_value)}
            />
            <Stat
              title="Emergencies"
              value={String(summary.emergency_leads)}
              sub={`${summary.unacknowledged_emergencies} unacknowledged`}
              tone={summary.unacknowledged_emergencies ? 'danger' : undefined}
            />
            <Stat
              title="Median first reply"
              value={formatSeconds(summary.median_first_response_seconds)}
              sub={`${summary.callback_list} on callback list`}
            />
          </section>

          <section className="grid-2">
            <WeeklyChart data={summary.weekly} />
            <div className="card">
              <h2>Where leads come from</h2>
              <ul className="source-list">
                {Object.entries(summary.by_source)
                  .sort((a, b) => b[1] - a[1])
                  .map(([k, n]) => (
                    <li key={k}>
                      <span>{label(SOURCE_LABELS, k)}</span>
                      <span className="meter">
                        <span style={{ width: `${(n / Math.max(1, summary.total_leads)) * 100}%` }} />
                      </span>
                      <b>{n}</b>
                    </li>
                  ))}
              </ul>
            </div>
          </section>
        </>
      )}

      <section className="card">
        <div className="row between wrap">
          <h2>Lead inbox</h2>
          <div className="filters">
            <input placeholder="Search name, email or phone" value={q} onChange={(e) => setQ(e.target.value)} />
            <select value={status} onChange={filter(setStatus)} aria-label="Status">
              <option value="">All statuses</option>
              {Object.entries(STATUS_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            <select value={urgency} onChange={filter(setUrgency)} aria-label="Urgency">
              <option value="">All urgencies</option>
              {Object.entries(URGENCY_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            <select value={source} onChange={filter(setSource)} aria-label="Source">
              <option value="">All sources</option>
              {Object.entries(SOURCE_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </div>
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Received</th>
                <th>Customer</th>
                <th>Service</th>
                <th>Urgency</th>
                <th>Source</th>
                <th>Status</th>
                <th>Owner</th>
                <th className="num">Estimate</th>
              </tr>
            </thead>
            <tbody>
              {page?.items.map((l) => (
                <tr key={l.id}>
                  <td title={dateTime(l.created_at)}>{timeAgo(l.created_at)}</td>
                  <td>
                    <Link to={`/leads/${l.id}`}>{l.contact.full_name}</Link>
                    <div className="muted small">{l.contact.city}, {l.contact.state}</div>
                  </td>
                  <td>{label(SERVICE_LABELS, l.service_type)}</td>
                  <td>
                    {l.urgency ? (
                      <span className={`pill urgency-${l.urgency}`}>{label(URGENCY_LABELS, l.urgency)}</span>
                    ) : (
                      <span className="muted small">Not qualified</span>
                    )}
                  </td>
                  <td>{label(SOURCE_LABELS, l.source)}</td>
                  <td><span className={`pill status-${l.status}`}>{label(STATUS_LABELS, l.status)}</span></td>
                  <td>{l.assigned_rep?.name ?? '—'}</td>
                  <td className="num">{money(l.estimate_amount)}</td>
                </tr>
              ))}
              {page && page.items.length === 0 && (
                <tr><td colSpan={8} className="muted center">No leads match these filters.</td></tr>
              )}
              {!page && <tr><td colSpan={8} className="muted center">Loading…</td></tr>}
            </tbody>
          </table>
        </div>

        {page && page.total > 0 && (
          <div className="row between pager">
            <span className="muted small">
              {offset + 1}–{Math.min(offset + PAGE_SIZE, page.total)} of {page.total}
            </span>
            <div className="row">
              <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>Previous</button>
              <button disabled={offset + PAGE_SIZE >= page.total} onClick={() => setOffset(offset + PAGE_SIZE)}>Next</button>
            </div>
          </div>
        )}
      </section>
    </>
  )
}
