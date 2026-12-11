import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from './api'
import { SERVICE_LABELS, label, timeAgo } from './format'
import type { EmergencyRow } from './types'

const POLL_MS = 15000

export function Brand({ to }: { to?: string }) {
  const inner = (
    <>
      <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M1 20 9 7l5 8 3-4.5 6 9.5z" fill="currentColor" />
        <circle cx="19" cy="5" r="2.5" fill="#ee6a27" />
      </svg>
      Summit Ridge
    </>
  )
  return to ? <Link to={to} className="brand">{inner}</Link> : <span className="brand">{inner}</span>
}

/** The header every dashboard page starts with, followed by the page content.
 *  `hero` gives the dark fluted-glass version. */
export function Page({ eyebrow, title, intro, actions, hero, children }: {
  eyebrow: React.ReactNode
  title: React.ReactNode
  intro?: React.ReactNode
  actions?: React.ReactNode
  hero?: boolean
  children?: React.ReactNode
}) {
  return (
    <>
      <section className={`page-head ${hero ? 'glass on-dark' : ''}`}>
        <div className="wrap-page">
          <div className="lede">
            <span className="eyebrow">{eyebrow}</span>
            <h1>{title}</h1>
            {intro && <p className="intro">{intro}</p>}
          </div>
          {actions && <div className="actions">{actions}</div>}
        </div>
      </section>
      <div className="wrap-page page-body">{children}</div>
    </>
  )
}

/** Shell for the public pages a customer opens from an email. */
export function PublicPage({ title, intro, children }: { title: React.ReactNode; intro?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <main>
      <header className="glass public-head">
        <div className="book-wrap">
          <Brand />
          <h1>{title}</h1>
          {intro && <p className="intro">{intro}</p>}
        </div>
      </header>
      <div className="book-wrap book-body">{children}</div>
    </main>
  )
}

/** Polls `load` every 15 seconds (and once right away). Returns the latest value and a refresh function. */
export function usePolled<T>(load: () => Promise<T>): [T | null, () => void] {
  const [value, setValue] = useState<T | null>(null)
  const refresh = useCallback(() => {
    load().then(setValue).catch(() => {})
  }, [load])
  useEffect(() => {
    refresh()
    const t = setInterval(refresh, POLL_MS)
    return () => clearInterval(t)
  }, [refresh])
  return [value, refresh]
}

const loadEmergencies = () => api.emergencies()

/** Red strip on every page while an emergency has not been acknowledged. */
export function EmergencyBanner() {
  const [rows, refresh] = usePolled<EmergencyRow[]>(loadEmergencies)
  const [error, setError] = useState<string | null>(null)
  if (!rows || rows.length === 0) return null

  async function acknowledge(id: number) {
    setError(null)
    try {
      await api.acknowledge(id)
      refresh()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not acknowledge')
    }
  }

  return (
    <div className="emergency-banner" role="alert">
      <div className="wrap-page">
      {rows.map((r) => (
        <div className="row" key={r.lead_id}>
          <strong>EMERGENCY</strong>
          <span>
            <Link to={`/leads/${r.lead_id}`}>{r.customer}</Link>
            {r.city ? `, ${r.city}` : ''} · {label(SERVICE_LABELS, r.service_type)} · received {timeAgo(r.created_at)}
            {r.escalated_at ? ' · manager alerted' : ''}
          </span>
          <button onClick={() => acknowledge(r.lead_id)}>Acknowledge</button>
        </div>
      ))}
      {error && <span className="small">{error}</span>}
      </div>
    </div>
  )
}

const loadCounts = async () => {
  const [errors, callbacks] = await Promise.all([api.errors(), api.callbacks()])
  return { errors: errors.total, callbacks: callbacks.length }
}

export function NavCounts({ children }: { children: (c: { errors: number; callbacks: number }) => React.ReactNode }) {
  const [counts] = usePolled(loadCounts)
  return <>{children(counts ?? { errors: 0, callbacks: 0 })}</>
}
