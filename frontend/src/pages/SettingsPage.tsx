import { useEffect, useState } from 'react'
import { api } from '../api'
import { Page } from '../components'
import { WEEKDAYS, hourLabel } from '../format'
import type { AppSettings, BusinessHours, OnCall, ReplyTemplate } from '../types'

type Save = (action: () => Promise<AppSettings>, done: string) => Promise<void>

function HoursCard({ s, save }: { s: AppSettings; save: Save }) {
  const [hours, setHours] = useState<BusinessHours>(s.business_hours)
  const toggle = (d: number) =>
    setHours((h) => ({ ...h, days: h.days.includes(d) ? h.days.filter((x) => x !== d) : [...h.days, d].sort() }))
  const invalid = hours.close_hour <= hours.open_hour || hours.days.length === 0

  return (
    <section className="card">
      <h2>Business hours</h2>
      <p className="muted small">
        The booking page only offers one-hour visits inside these hours ({s.timezone} time). Visits that are already booked
        stay where they are.
      </p>
      <div className="row wrap">
        <label className="inline">Open
          <select disabled={!s.can_edit} value={hours.open_hour} onChange={(e) => setHours({ ...hours, open_hour: Number(e.target.value) })}>
            {Array.from({ length: 23 }, (_, h) => <option key={h} value={h}>{hourLabel(h)}</option>)}
          </select>
        </label>
        <label className="inline">Close
          <select disabled={!s.can_edit} value={hours.close_hour} onChange={(e) => setHours({ ...hours, close_hour: Number(e.target.value) })}>
            {Array.from({ length: 23 }, (_, h) => h + 1).map((h) => <option key={h} value={h}>{hourLabel(h)}</option>)}
          </select>
        </label>
      </div>
      <div className="row wrap days-pick" role="group" aria-label="Working days">
        {WEEKDAYS.map((name, d) => (
          <label key={d} className="inline">
            <input type="checkbox" disabled={!s.can_edit} checked={hours.days.includes(d)} onChange={() => toggle(d)} />
            {name.slice(0, 3)}
          </label>
        ))}
      </div>
      {invalid && <p className="error-text small">Closing time must be after opening time, and at least one day must be on.</p>}
      <button className="primary" disabled={!s.can_edit || invalid} onClick={() => save(() => api.saveBusinessHours(hours), 'Business hours saved.')}>
        Save hours
      </button>
    </section>
  )
}

function OnCallCard({ s, save }: { s: AppSettings; save: Save }) {
  const [oncall, setOncall] = useState<Pick<OnCall, 'default_rep_id' | 'schedule'>>({
    default_rep_id: s.on_call.default_rep_id,
    schedule: s.on_call.schedule,
  })
  const field = (v: string) => (v === '' ? null : Number(v))
  const nameOf = (id: number | null) => s.reps.find((r) => r.id === id)?.name ?? 'nobody'

  return (
    <section className="card">
      <h2>On-call schedule</h2>
      <p className="muted small">
        Emergency alerts go to the person on call for today. Days left on “Default” use the default on-call person. Right now
        that is <b>{nameOf(s.on_call.current_rep_id)}</b>.
      </p>
      <div className="oncall-grid">
        <label>Default on-call
          <select disabled={!s.can_edit} value={oncall.default_rep_id ?? ''} onChange={(e) => setOncall({ ...oncall, default_rep_id: field(e.target.value) })}>
            <option value="">Nobody (alerts go to the manager)</option>
            {s.reps.map((r) => <option key={r.id} value={r.id}>{r.name} ({r.role})</option>)}
          </select>
        </label>
        {WEEKDAYS.map((name, d) => (
          <label key={d}>{name}
            <select
              disabled={!s.can_edit}
              value={oncall.schedule[String(d)] ?? ''}
              onChange={(e) => setOncall({ ...oncall, schedule: { ...oncall.schedule, [String(d)]: field(e.target.value) } })}
            >
              <option value="">Default</option>
              {s.reps.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
            </select>
          </label>
        ))}
      </div>
      <button className="primary" disabled={!s.can_edit} onClick={() => save(() => api.saveOnCall(oncall), 'On-call schedule saved.')}>
        Save schedule
      </button>
    </section>
  )
}

function ReplyCard({ s, save }: { s: AppSettings; save: Save }) {
  const [tpl, setTpl] = useState<ReplyTemplate>(s.reply_template)
  const fill = (t: string) => t.replace('{first_name}', 'Sarah').replace('{company}', 'Summit Ridge Heating & Cooling')
  const parts: { key: keyof ReplyTemplate; title: string }[] = [
    { key: 'greeting', title: 'Opening line' },
    { key: 'normal', title: 'Normal request: invitation to book' },
    { key: 'urgent', title: 'Urgent request: what happens next' },
  ]
  const empty = parts.some((p) => !tpl[p.key].trim())

  return (
    <section className="card">
      <h2>Instant reply email</h2>
      <p className="muted small">
        Sent within seconds of an inquiry. You can use {s.placeholders.map((p) => <code key={p}>{p}</code>).reduce<React.ReactNode[]>((a, c, i) => (i ? [...a, ' and ', c] : [c]), [])}.
        The booking link is always added, and urgent replies always include the gas and carbon monoxide safety note.
      </p>
      <div className="reply-edit">
        {parts.map(({ key, title }) => (
          <label key={key}>{title}
            <textarea rows={2} maxLength={400} disabled={!s.can_edit} value={tpl[key]} onChange={(e) => setTpl({ ...tpl, [key]: e.target.value })} />
          </label>
        ))}
      </div>
      <h3>Preview (normal request)</h3>
      <blockquote>
        {fill(tpl.greeting)}{'\n\n'}{fill(tpl.normal)}{'\n\n'}https://…/book/your-private-link
      </blockquote>
      <div className="row">
        <button className="primary" disabled={!s.can_edit || empty} onClick={() => save(() => api.saveReplyTemplate(tpl), 'Reply wording saved. New inquiries use it straight away.')}>
          Save wording
        </button>
        <button disabled={!s.can_edit} onClick={() => setTpl(s.reply_defaults)}>Reset to the original wording</button>
      </div>
    </section>
  )
}

export default function SettingsPage() {
  const [settings, setSettings] = useState<AppSettings | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  // Bumped after each save so the forms reload from what the server stored.
  const [version, setVersion] = useState(0)

  useEffect(() => {
    api.settings().then(setSettings).catch((e) => setError(e.message))
  }, [])

  const save: Save = async (action, done) => {
    setError(null)
    setNotice(null)
    try {
      setSettings(await action())
      setVersion((v) => v + 1)
      setNotice(done)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Something went wrong')
    }
  }

  return (
    <Page eyebrow="Office" title="Settings" intro="Business hours, who is on call, and the wording of the first email a customer gets.">
      {error && <div className="error" role="alert">{error}</div>}
      {notice && <div className="notice" role="status">{notice}</div>}
      {settings && !settings.can_edit && (
        <div className="notice">You can look at these settings, but only an admin can change them.</div>
      )}
      {!settings && !error && <p className="muted">Loading…</p>}
      {settings && (
        <>
          <HoursCard key={`h${version}`} s={settings} save={save} />
          <OnCallCard key={`o${version}`} s={settings} save={save} />
          <ReplyCard key={`r${version}`} s={settings} save={save} />
        </>
      )}
    </Page>
  )
}
