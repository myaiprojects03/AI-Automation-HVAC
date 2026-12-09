import { BrowserRouter, Link, Navigate, NavLink, Outlet, Route, Routes } from 'react-router-dom'
import { AuthProvider, useAuth } from './auth'
import { EmergencyBanner, NavCounts } from './components'
import AuthPage from './pages/AuthPage'
import BookingPage from './pages/BookingPage'
import CallbacksPage from './pages/CallbacksPage'
import Dashboard from './pages/Dashboard'
import ErrorsPage from './pages/ErrorsPage'
import EstimatesPage from './pages/EstimatesPage'
import LeadDetail from './pages/LeadDetail'
import PipelinePage from './pages/PipelinePage'
import SettingsPage from './pages/SettingsPage'
import UnsubscribePage from './pages/UnsubscribePage'

function Layout() {
  const { user, loading, logout } = useAuth()
  if (loading) return <p className="muted center pad">Loading…</p>
  if (!user) return <Navigate to="/login" replace />
  return (
    <>
      <header className="topbar">
        <div className="topbar-left">
          <Link to="/" className="brand">Summit Ridge Heating &amp; Cooling</Link>
          <nav className="nav" aria-label="Main">
            <NavLink to="/" end>Dashboard</NavLink>
            <NavLink to="/pipeline">Pipeline</NavLink>
            <NavLink to="/estimates">Estimates</NavLink>
            <NavCounts>
              {(c) => (
                <>
                  <NavLink to="/callbacks">Callbacks{c.callbacks > 0 && <span className="badge soft">{c.callbacks}</span>}</NavLink>
                  <NavLink to="/errors">Errors{c.errors > 0 && <span className="badge">{c.errors}</span>}</NavLink>
                </>
              )}
            </NavCounts>
            <NavLink to="/settings">Settings</NavLink>
          </nav>
        </div>
        <div className="row">
          <span className="muted small">{user.full_name}</span>
          <button onClick={logout}>Sign out</button>
        </div>
      </header>
      <EmergencyBanner />
      <main className="container">
        <Outlet />
      </main>
    </>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<AuthPage mode="login" />} />
          <Route path="/signup" element={<AuthPage mode="signup" />} />
          <Route path="/book/:token" element={<BookingPage />} />
          <Route path="/unsubscribe/:token" element={<UnsubscribePage />} />
          <Route element={<Layout />}>
            <Route index element={<Dashboard />} />
            <Route path="/leads/:id" element={<LeadDetail />} />
            <Route path="/pipeline" element={<PipelinePage />} />
            <Route path="/estimates" element={<EstimatesPage />} />
            <Route path="/callbacks" element={<CallbacksPage />} />
            <Route path="/errors" element={<ErrorsPage />} />
            <Route path="/settings" element={<SettingsPage />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  )
}
