import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from './api'
import { SERVICE_LABELS, label, timeAgo } from './format'
import type { EmergencyRow } from './types'

const POLL_MS = 15000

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
      {rows.map((r) => (
        <div className="row" key={r.lead_id}>
          <strong>EMERGENCY</strong>
          <span>
            <Link to={`/leads/${r.lead_id}`}>{r.customer}</Link>
            {r.city ? `, ${r.city}` : ''} · {label(SERVICE_LABELS, r.service_type)} · received {timeAgo(r.created_at)}
            {r.escalated_at ? ' · manager alerted' : ''}
          </span>
          <button className="primary" onClick={() => acknowledge(r.lead_id)}>Acknowledge</button>
        </div>
      ))}
      {error && <span className="error-text small">{error}</span>}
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
