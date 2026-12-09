export const STATUS_LABELS: Record<string, string> = {
  new: 'New',
  contacted: 'Contacted',
  qualified: 'Qualified',
  booked: 'Booked',
  estimate_sent: 'Estimate sent',
  won: 'Won',
  completed: 'Completed',
  lost: 'Lost',
}

export const SOURCE_LABELS: Record<string, string> = {
  website: 'Website form',
  facebook: 'Facebook Ads',
  email: 'Email',
  phone: 'Phone call',
  campaign: 'Seasonal campaign',
}

export const SERVICE_LABELS: Record<string, string> = {
  ac_repair: 'AC repair',
  furnace_repair: 'Furnace repair',
  system_install: 'System install',
  maintenance: 'Maintenance',
  duct_cleaning: 'Duct cleaning',
  thermostat: 'Thermostat',
  air_quality: 'Air quality',
  other: 'Other',
}

export const URGENCY_LABELS: Record<string, string> = {
  emergency: 'Emergency',
  high: 'High',
  normal: 'Normal',
  low: 'Low',
}

export const label = (map: Record<string, string>, key: string | null) => (key ? (map[key] ?? key) : '—')

export const money = (v: string | number | null) =>
  v === null ? '—' : Number(v).toLocaleString('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 })

export const dateTime = (iso: string | null) =>
  iso
    ? new Date(iso).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
    : '—'

export function timeAgo(iso: string): string {
  const mins = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000))
  if (mins < 60) return `${mins}m ago`
  const hrs = Math.round(mins / 60)
  if (hrs < 48) return `${hrs}h ago`
  return `${Math.round(hrs / 24)}d ago`
}

export function formatPhone(p: string | null): string {
  if (!p) return '—'
  const d = p.replace(/\D/g, '').slice(-10)
  return d.length === 10 ? `(${d.slice(0, 3)}) ${d.slice(3, 6)}-${d.slice(6)}` : p
}

export function formatSeconds(s: number | null): string {
  if (s === null) return '—'
  return s < 90 ? `${Math.round(s)}s` : `${Math.round(s / 60)}m`
}

export const slotTime = (iso: string, timeZone: string) =>
  new Date(iso).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone })

export const slotDateTime = (iso: string, timeZone: string) =>
  new Date(iso).toLocaleString('en-US', {
    weekday: 'long', month: 'long', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short', timeZone,
  })

// "2026-12-15" -> "Tue, Dec 15". Parsed as noon UTC so no time zone can push it to a neighbouring day.
export const dayLabel = (date: string) =>
  new Date(`${date}T12:00:00Z`).toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' })
