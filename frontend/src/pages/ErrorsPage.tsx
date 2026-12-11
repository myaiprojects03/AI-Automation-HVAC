import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { Page } from '../components'
import { dateTime, emailKind, timeAgo } from '../format'
import type { ErrorReport } from '../types'

export default function ErrorsPage() {
  const [report, setReport] = useState<ErrorReport | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  const load = () => api.errors().then(setReport).catch((e) => setError(e.message))
  useEffect(() => {
    load()
  }, [])

  async function retry(key: string, action: () => Promise<string>) {
    setBusy(key)
    setError(null)
    try {
      setNotice(await action())
    } catch (e) {
      setNotice(null)
      setError(e instanceof Error ? e.message : 'Something went wrong')
    } finally {
      setBusy(null)
      await load()
    }
  }

  return (
    <Page
      eyebrow="Operations"
      title="Error monitor"
      intro="Things that did not go through and still need attention. Most are retried automatically; the buttons below try again right now. An item disappears once it has been sent or fixed."
      actions={<button onClick={load}>Refresh</button>}
    >
      {error && <div className="error" role="alert">{error}</div>}
      {notice && <div className="notice" role="status">{notice}</div>}
      {report && report.total === 0 && <div className="card center pad grid-bg"><strong>All clear.</strong> <span className="muted">Nothing needs attention.</span></div>}

      {report && report.emails.length > 0 && (
        <section className="card">
          <h2>Emails that failed to send ({report.emails.length})</h2>
          <div className="table-wrap">
            <table>
              <thead><tr><th>When</th><th>Customer</th><th>Email</th><th>Error</th><th /></tr></thead>
              <tbody>
                {report.emails.map((e) => (
                  <tr key={e.id}>
                    <td title={dateTime(e.created_at)}>{timeAgo(e.created_at)}</td>
                    <td><Link to={`/leads/${e.lead_id}`}>{e.customer}</Link><div className="muted small">{e.to_email}</div></td>
                    <td>{emailKind(e.kind)}{e.auto_retry && <div className="muted small">Also retried automatically</div>}</td>
                    <td className="small error-text"><div className="clamp" title={e.error ?? undefined}>{e.error ?? 'Unknown error'}</div></td>
                    <td className="num">
                      <button disabled={busy === `e${e.id}`} onClick={() => retry(`e${e.id}`, async () => (await api.retryEmail(e.id)).message)}>Retry</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {report && report.crm.length > 0 && (
        <section className="card">
          <h2>Leads that did not reach HubSpot ({report.crm.length})</h2>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Last try</th><th>Customer</th><th>Error</th><th /></tr></thead>
              <tbody>
                {report.crm.map((c) => (
                  <tr key={c.lead_id}>
                    <td>{c.last_attempt_at ? timeAgo(c.last_attempt_at) : '—'}</td>
                    <td>
                      <Link to={`/leads/${c.lead_id}`}>{c.customer}</Link>
                      <div className="muted small">{c.gave_up ? 'Gave up retrying: needs a fix first' : `Attempt ${c.attempts}, retrying automatically`}</div>
                    </td>
                    <td className="small error-text"><div className="clamp" title={c.error ?? undefined}>{c.error ?? 'Unknown error'}</div></td>
                    <td className="num">
                      <button disabled={busy === `c${c.lead_id}`} onClick={() => retry(`c${c.lead_id}`, async () => {
                        const l = await api.syncLeadToCrm(c.lead_id)
                        return l.crm_sync_status === 'ok' ? `${c.customer} is now in HubSpot.` : 'It failed again. See the error.'
                      })}>Retry</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {report && report.stuck.length > 0 && (
        <section className="card">
          <h2>Leads the pipeline crashed on ({report.stuck.length})</h2>
          <p className="muted small">Processing stopped part way. Running the pipeline again does the remaining steps once the cause is gone.</p>
          <ul className="plain">
            {report.stuck.map((s) => (
              <li key={s.lead_id} className="row between">
                <span>
                  <Link to={`/leads/${s.lead_id}`}>{s.customer}</Link> <span className="muted small">received {timeAgo(s.created_at)}</span>
                  {s.error && <div className="small error-text clamp" title={s.error}>{s.error}</div>}
                </span>
                <button disabled={busy === `s${s.lead_id}`} onClick={() => retry(`s${s.lead_id}`, async () => (await api.retryStuckLead(s.lead_id)).message)}>Run pipeline</button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </Page>
  )
}
