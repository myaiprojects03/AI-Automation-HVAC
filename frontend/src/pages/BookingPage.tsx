import { useCallback, useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { ApiError, api } from '../api'
import { dayLabel, slotDateTime, slotTime } from '../format'
import type { BookingInfo, SlotsResponse } from '../types'

// Public page: no login. The token in the URL identifies the lead.
export default function BookingPage() {
  const { token = '' } = useParams()
  const [info, setInfo] = useState<BookingInfo | null>(null)
  const [slots, setSlots] = useState<SlotsResponse | null>(null)
  const [invalid, setInvalid] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [day, setDay] = useState<string | null>(null)
  const [chosen, setChosen] = useState<string | null>(null)
  const [picking, setPicking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<'booked' | 'rescheduled' | 'cancelled' | null>(null)

  const loadSlots = useCallback(async () => {
    const s = await api.bookingSlots(token)
    setSlots(s)
    setDay((d) => (d && s.days.some((x) => x.date === d) ? d : (s.days[0]?.date ?? null)))
    setChosen(null)
  }, [token])

  useEffect(() => {
    Promise.all([api.bookingInfo(token), api.bookingSlots(token)])
      .then(([i, s]) => {
        setInfo(i)
        setSlots(s)
        setDay(s.days[0]?.date ?? null)
        setPicking(i.appointment === null)
      })
      .catch((e) => (e instanceof ApiError && e.status === 404 ? setInvalid(true) : setError(e.message)))
  }, [token])

  async function confirm() {
    if (!chosen) return
    setBusy(true)
    setError(null)
    const hadOne = info?.appointment != null
    try {
      setInfo(await api.book(token, chosen))
      setDone(hadOne ? 'rescheduled' : 'booked')
      setPicking(false)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not book that time')
      if (e instanceof ApiError && e.status === 409) await loadSlots() // someone took it: show fresh times
    } finally {
      setBusy(false)
    }
  }

  async function cancel() {
    if (!window.confirm('Cancel this appointment?')) return
    setBusy(true)
    setError(null)
    try {
      setInfo(await api.cancelBooking(token))
      await loadSlots()
      setDone('cancelled')
      setPicking(false)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not cancel')
    } finally {
      setBusy(false)
    }
  }

  if (invalid) {
    return (
      <main className="book-wrap">
        <div className="card">
          <h1>Link not found</h1>
          <p className="muted">This booking link isn't valid. Please use the link from your email.</p>
        </div>
      </main>
    )
  }
  if (!info || !slots) return <main className="book-wrap"><p className="muted">{error ?? 'Loading…'}</p></main>

  const tz = info.timezone
  const times = slots.days.find((d) => d.date === day)?.slots ?? []

  return (
    <main className="book-wrap">
      <p className="muted small">{info.company_name}</p>
      <h1>Hi {info.first_name}, let's find a time</h1>
      <p className="muted">Pick a {info.slot_minutes}-minute visit window. Times are in {tz.replace('_', ' ')} time.</p>

      {error && <div className="error" role="alert">{error}</div>}

      {done && (
        <div className="card confirmed" role="status">
          <h2>
            {done === 'booked' && "You're booked"}
            {done === 'rescheduled' && 'Your appointment was moved'}
            {done === 'cancelled' && 'Your appointment was cancelled'}
          </h2>
          <p className="small">
            {done === 'cancelled'
              ? "We've emailed you a confirmation. You can book a new time below whenever you like."
              : 'A confirmation email is on its way, and we will remind you before the visit.'}
          </p>
        </div>
      )}

      {info.appointment && (
        <div className="card">
          <h2>Your appointment</h2>
          <p><b>{slotDateTime(info.appointment.starts_at, tz)}</b></p>
          <div className="row">
            {!picking && <button onClick={() => { setPicking(true); setDone(null) }} disabled={busy}>Change time</button>}
            <button className="danger" onClick={cancel} disabled={busy}>Cancel appointment</button>
          </div>
        </div>
      )}

      {picking && (
        <div className="card">
          <h2>{info.appointment ? 'Choose a new time' : 'Choose a time'}</h2>
          {slots.days.length === 0 ? (
            <p className="muted">No times are open right now. Please check back soon or call us.</p>
          ) : (
            <>
              <div className="days" role="tablist" aria-label="Day">
                {slots.days.map((d) => (
                  <button key={d.date} className={d.date === day ? 'active' : ''} onClick={() => { setDay(d.date); setChosen(null) }}>
                    {dayLabel(d.date)}
                  </button>
                ))}
              </div>
              <div className="slots" aria-label="Times">
                {times.map((t) => (
                  <button key={t} className={t === chosen ? 'active' : ''} onClick={() => setChosen(t)}>
                    {slotTime(t, tz)}
                  </button>
                ))}
              </div>
              <button className="primary" disabled={!chosen || busy} onClick={confirm}>
                {busy ? 'Please wait…' : chosen ? `Confirm ${slotTime(chosen, tz)}` : 'Pick a time'}
              </button>
            </>
          )}
        </div>
      )}
    </main>
  )
}
