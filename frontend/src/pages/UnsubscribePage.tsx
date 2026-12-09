import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { ApiError, api } from '../api'
import type { UnsubscribeInfo } from '../types'

// Public page: no login. The token in the emailed link identifies the customer.
export default function UnsubscribePage() {
  const { token = '' } = useParams()
  const [info, setInfo] = useState<UnsubscribeInfo | null>(null)
  const [invalid, setInvalid] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api
      .unsubscribeInfo(token)
      .then(setInfo)
      .catch((e) => (e instanceof ApiError && e.status === 404 ? setInvalid(true) : setError(e.message)))
  }, [token])

  async function change(action: 'unsubscribe' | 'resubscribe') {
    setBusy(true)
    setError(null)
    try {
      setInfo(await (action === 'unsubscribe' ? api.unsubscribe(token) : api.resubscribe(token)))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Something went wrong')
    } finally {
      setBusy(false)
    }
  }

  if (invalid) {
    return (
      <main className="book-wrap">
        <div className="card">
          <h1>Link not found</h1>
          <p className="muted">This unsubscribe link isn't valid. Please use the link from the email.</p>
        </div>
      </main>
    )
  }
  if (!info) return <main className="book-wrap"><p className="muted">{error ?? 'Loading…'}</p></main>

  return (
    <main className="book-wrap">
      <p className="muted small">{info.company_name}</p>
      <div className="card">
        {info.unsubscribed ? (
          <>
            <h1>You're unsubscribed</h1>
            <p className="muted">
              Hi {info.first_name}, you won't get follow-ups, offers or review requests from us any more. You will still get
              emails about appointments you book with us.
            </p>
            <button disabled={busy} onClick={() => change('resubscribe')}>Undo: subscribe me again</button>
          </>
        ) : (
          <>
            <h1>Unsubscribe from our emails?</h1>
            <p className="muted">
              Hi {info.first_name}, this stops follow-ups, seasonal offers and review requests. Emails about appointments
              you book with us will still reach you.
            </p>
            <button className="primary" disabled={busy} onClick={() => change('unsubscribe')}>Unsubscribe me</button>
          </>
        )}
        {error && <p className="error">{error}</p>}
      </div>
    </main>
  )
}
