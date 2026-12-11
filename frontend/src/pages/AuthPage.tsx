import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import { api } from '../api'
import { useAuth } from '../auth'
import { Brand } from '../components'

export default function AuthPage({ mode }: { mode: 'login' | 'signup' }) {
  const { user, login, signup } = useAuth()
  const navigate = useNavigate()
  const [fullName, setFullName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [signupOpen, setSignupOpen] = useState<boolean | null>(null)

  useEffect(() => {
    api.authConfig().then((c) => setSignupOpen(c.signup_enabled)).catch(() => setSignupOpen(null))
  }, [])

  if (user) return <Navigate to="/" replace />
  if (mode === 'signup' && signupOpen === false) return <Navigate to="/login" replace />

  const isSignup = mode === 'signup'

  async function onSubmit(e: FormEvent) {
    e.preventDefault()
    setError(null)
    setBusy(true)
    try {
      if (isSignup) await signup(fullName, email, password)
      else await login(email, password)
      navigate('/', { replace: true })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="auth-wrap">
      <section className="auth-hero glass">
        <Brand />
        <div>
          <span className="eyebrow">Lead automation for home services</span>
          <h2>Every inquiry answered in seconds.</h2>
          <p className="intro">
            Replies, qualification, booking, CRM and follow-ups for your service business, in one place.
          </p>
        </div>
        <div className="auth-points">
          <div><b>24/7</b>Instant replies, day or night</div>
          <div><b>5 min</b>Before an unanswered emergency escalates</div>        </div>
      </section>
      <section className="auth-side">
      <form className="auth-form" onSubmit={onSubmit}>
        <div>
          <span className="eyebrow">{isSignup ? 'Get started' : 'Welcome back'}</span>
          <h1>{isSignup ? 'Create your account' : 'Sign in'}</h1>
        </div>

        {isSignup && (
          <label>
            Full name
            <input value={fullName} onChange={(e) => setFullName(e.target.value)} required autoComplete="name" />
          </label>
        )}
        <label>
          Email
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="email" />
        </label>
        <label>
          Password
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            minLength={isSignup ? 8 : undefined}
            autoComplete={isSignup ? 'new-password' : 'current-password'}
          />
          {isSignup && <span className="hint">At least 8 characters</span>}
        </label>

        {error && <div className="error" role="alert">{error}</div>}

        <button className="primary" disabled={busy}>
          {busy ? 'Please wait…' : isSignup ? 'Create account' : 'Sign in'}
        </button>

        {isSignup ? (
          <p className="muted small">Already have an account? <Link to="/login">Sign in</Link></p>
        ) : (
          signupOpen && <p className="muted small">New here? <Link to="/signup">Create an account</Link></p>
        )}
        <p className="muted small demo-note">Portfolio demo: all leads and customers are fictional.</p>
      </form>
      </section>
    </main>
  )
}
