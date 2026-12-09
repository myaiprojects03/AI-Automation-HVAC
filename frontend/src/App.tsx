import { BrowserRouter, Link, Navigate, Outlet, Route, Routes } from 'react-router-dom'
import { AuthProvider, useAuth } from './auth'
import AuthPage from './pages/AuthPage'
import BookingPage from './pages/BookingPage'
import Dashboard from './pages/Dashboard'
import LeadDetail from './pages/LeadDetail'
import UnsubscribePage from './pages/UnsubscribePage'

function Layout() {
  const { user, loading, logout } = useAuth()
  if (loading) return <p className="muted center pad">Loading…</p>
  if (!user) return <Navigate to="/login" replace />
  return (
    <>
      <header className="topbar">
        <Link to="/" className="brand">Summit Ridge Heating &amp; Cooling</Link>
        <div className="row">
          <span className="muted small">{user.full_name}</span>
          <button onClick={logout}>Sign out</button>
        </div>
      </header>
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
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  )
}
