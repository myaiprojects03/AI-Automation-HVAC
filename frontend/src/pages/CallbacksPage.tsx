import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { SERVICE_LABELS, URGENCY_LABELS, formatPhone, label, timeAgo } from '../format'
import type { CallbackRow } from '../types'

export default function CallbacksPage() {
  const [rows, setRows] = useState<CallbackRow[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<number | null>(null)

  const load = () => api.callbacks().then(setRows).catch((e) => setError(e.message))
  useEffect(() => {
    load()
  }, [])

  async function called(id: number) {
    setBusy(id)
    setError(null)
    try {
      await api.customerCalled(id)
      await load()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Something went wrong')
    } finally {
      setBusy(null)
    }
  }

  return (
    <>
      <div className="row between">
        <h1>Callback list</h1>
        {rows && <span className="muted">{rows.length} waiting</span>}
      </div>
      <p className="muted small">
        These people left a phone number but no email, so there was nobody to send the instant reply to. Call them, then press
        “I called them”. Emergencies are at the top.
      </p>
      {error && <div className="error" role="alert">{error}</div>}
      <section className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Received</th>
                <th>Customer</th>
                <th>What they said</th>
                <th>Owner</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows?.map((r) => (
                <tr key={r.lead_id} className={r.is_emergency ? 'row-danger' : undefined}>
                  <td>{timeAgo(r.created_at)}</td>
                  <td>
                    <Link to={`/leads/${r.lead_id}`}>{r.customer}</Link>
                    <div>{r.phone ? <a href={`tel:${r.phone}`}>{formatPhone(r.phone)}</a> : <span className="muted">No phone</span>}</div>
                    <div className="muted small">{r.city}</div>
                  </td>
                  <td>
                    <div className="small">{r.message}</div>
                    <div className="row small">
                      {r.urgency && <span className={`pill urgency-${r.urgency}`}>{label(URGENCY_LABELS, r.urgency)}</span>}
                      <span className="muted">{label(SERVICE_LABELS, r.service_type)}</span>
                    </div>
                  </td>
                  <td>{r.rep_name ?? '—'}</td>
                  <td className="num">
                    <button className="primary" disabled={busy === r.lead_id} onClick={() => called(r.lead_id)}>I called them</button>
                  </td>
                </tr>
              ))}
              {rows && rows.length === 0 && <tr><td colSpan={5} className="muted center">Nobody is waiting for a call.</td></tr>}
              {!rows && !error && <tr><td colSpan={5} className="muted center">Loading…</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </>
  )
}
