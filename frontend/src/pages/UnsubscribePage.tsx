import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { ApiError, api } from '../api'
import { PublicPage } from '../components'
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
    return <PublicPage title="Link not found" intro="This unsubscribe link isn't valid. Please use the link from the email." />
  }
  if (!info) return <PublicPage title="Email preferences" intro={error ?? 'Loading…'} />

  return (
    <PublicPage title={info.unsubscribed ? "You're unsubscribed" : 'Unsubscribe from our emails?'} intro={info.company_name}>
      <div className="card">
        {info.unsubscribed ? (
          <>
            <p className="muted">
              Hi {info.first_name}, you won't get follow-ups, offers or review requests from us any more. You will still get
              emails about appointments you book with us.
            </p>
            <button disabled={busy} onClick={() => change('resubscribe')}>Undo: subscribe me again</button>
          </>
        ) : (
          <>
            <p className="muted">
              Hi {info.first_name}, this stops follow-ups, seasonal offers and review requests. Emails about appointments
              you book with us will still reach you.
            </p>
            <button className="primary" disabled={busy} onClick={() => change('unsubscribe')}>Unsubscribe me</button>
          </>
        )}
        {error && <p className="error">{error}</p>}
      </div>
    </PublicPage>
  )
}
