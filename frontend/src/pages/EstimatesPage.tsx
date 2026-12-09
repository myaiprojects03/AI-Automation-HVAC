import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { SERVICE_LABELS, dateTime, formatPhone, label, money } from '../format'
import type { EstimateList } from '../types'

export default function EstimatesPage() {
  const [data, setData] = useState<EstimateList | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<number | null>(null)

  const load = () => api.estimates().then(setData).catch((e) => setError(e.message))
  useEffect(() => {
    load()
  }, [])

  async function replied(id: number) {
    setBusy(id)
    setError(null)
    try {
      await api.customerReplied(id)
      await load()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Something went wrong')
    } finally {
      setBusy(null)
    }
  }

  return (
    <>
      <div className="row between wrap">
        <h1>Open estimates</h1>
        {data && (
          <span className="muted">
            {data.items.length} open · <b>{money(data.total_value)}</b> waiting for an answer
          </span>
        )}
      </div>
      <p className="muted small">
        Oldest first. The automation emails each customer after 3, 7 and 14 days, and stops when they reply or opt out. When
        it runs out of steps, the next move is a phone call.
      </p>
      {error && <div className="error" role="alert">{error}</div>}
      <section className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Customer</th>
                <th>Service</th>
                <th className="num">Amount</th>
                <th>Sent</th>
                <th>Follow-up</th>
                <th>Owner</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data?.items.map((r) => (
                <tr key={r.lead_id}>
                  <td>
                    <Link to={`/leads/${r.lead_id}`}>{r.customer}</Link>
                    <div className="muted small">{formatPhone(r.phone)}</div>
                  </td>
                  <td>{label(SERVICE_LABELS, r.service_type)}</td>
                  <td className="num">{money(r.amount)}</td>
                  <td title={dateTime(r.sent_at)}>{r.days_open === 0 ? 'Today' : `${r.days_open} day${r.days_open === 1 ? '' : 's'} ago`}</td>
                  <td>
                    <span className={`pill tone-${r.follow_up_tone}`}>{r.follow_up}</span>
                    <div className="muted small">
                      {r.follow_ups_sent} follow-up{r.follow_ups_sent === 1 ? '' : 's'} sent
                      {r.next_due_at && ` · next ${dateTime(r.next_due_at)}`}
                    </div>
                  </td>
                  <td>{r.rep_name ?? '—'}</td>
                  <td className="num">
                    {!r.customer_replied && (
                      <button disabled={busy === r.lead_id} onClick={() => replied(r.lead_id)}>Customer replied</button>
                    )}
                  </td>
                </tr>
              ))}
              {data && data.items.length === 0 && <tr><td colSpan={7} className="muted center">No open estimates.</td></tr>}
              {!data && !error && <tr><td colSpan={7} className="muted center">Loading…</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </>
  )
}
