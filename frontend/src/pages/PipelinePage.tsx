import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { Page } from '../components'
import { SERVICE_LABELS, STAGE_LABELS, dateTime, label, money, timeAgo } from '../format'
import type { Board, BoardCard } from '../types'

function Card({ c }: { c: BoardCard }) {
  return (
    <Link to={`/leads/${c.id}`} className={`kcard ${c.is_emergency ? 'emergency' : ''}`}>
      <div className="row between">
        <strong>{c.customer}</strong>
        {c.is_emergency && <span className="pill urgency-emergency">Emergency</span>}
      </div>
      <div className="muted small">{label(SERVICE_LABELS, c.service_type)}{c.city ? ` · ${c.city}` : ''}</div>
      {c.appointment_at && <div className="small">Visit: {dateTime(c.appointment_at)}</div>}
      {c.estimate_amount && <div className="small">Estimate: <b>{money(c.estimate_amount)}</b></div>}
      <div className="muted small">{timeAgo(c.created_at)}{c.rep_name ? ` · ${c.rep_name}` : ''}</div>
    </Link>
  )
}

export default function PipelinePage() {
  const [board, setBoard] = useState<Board | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = () => api.board().then(setBoard).catch((e) => setError(e.message))
  useEffect(() => {
    load()
  }, [])

  return (
    <Page
      eyebrow="Sales"
      title="Pipeline"
      intro="Every lead by stage. Cards move on their own when the booking page, the job buttons or the pipeline change a lead's status. Open a card to act on it."
      actions={<button onClick={load}>Refresh</button>}
    >
      {error && <div className="error" role="alert">{error}</div>}
      {!board && !error && <p className="muted">Loading…</p>}
      {board && (
        <div className="board">
          {board.columns.map((col) => (
            <section className="kcol" key={col.stage} aria-label={STAGE_LABELS[col.stage]}>
              <header>
                <h2>{STAGE_LABELS[col.stage] ?? col.stage}</h2>
                <span className="pill">{col.total}</span>
              </header>
              {Number(col.value) > 0 && <div className="muted small">{money(col.value)} in estimates</div>}
              <div className="kcards">
                {col.cards.map((c) => <Card key={c.id} c={c} />)}
                {col.cards.length === 0 && <p className="muted small">Nothing here.</p>}
                {col.total > col.cards.length && (
                  <p className="muted small">
                    Showing the latest {col.cards.length} of {col.total}. <Link to="/">Search the full inbox</Link>.
                  </p>
                )}
              </div>
            </section>
          ))}
        </div>
      )}
    </Page>
  )
}
