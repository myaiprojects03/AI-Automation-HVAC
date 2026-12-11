import type { AppSettings, Board, BookingInfo, BusinessHours, CallbackRow, ErrorReport, EmergencyRow, EstimateList, OnCall, ReplyTemplate, Campaign, CampaignPreview, CrmStatus, FollowupRun, UnsubscribeInfo, DemoLeadOptions, IntakeResult, LeadDetail, LeadPage, SlotsResponse, Summary, TokenResponse } from './types'

const TOKEN_KEY = 'hvac_token'

export const tokenStore = {
  get: () => localStorage.getItem(TOKEN_KEY),
  set: (t: string) => localStorage.setItem(TOKEN_KEY, t),
  clear: () => localStorage.removeItem(TOKEN_KEY),
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

let onUnauthorized: () => void = () => {}
export const setUnauthorizedHandler = (fn: () => void) => {
  onUnauthorized = fn
}

// Empty in development (Vite proxies /api). Hosted, the API is a separate site: VITE_API_URL is its address.
const API_BASE = (import.meta.env.VITE_API_URL ?? '').replace(/\/+$/, '')

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body) headers.set('Content-Type', 'application/json')
  const token = tokenStore.get()
  if (token) headers.set('Authorization', `Bearer ${token}`)

  const res = await fetch(API_BASE + path, { ...init, headers })
  if (!res.ok) {
    let message = res.statusText
    try {
      const data = await res.json()
      const detail = data.detail
      message = typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.map((d) => d.msg).join(', ') : message
    } catch {
      /* non-JSON error body */
    }
    // A bad login is a 401 too, so only treat it as an expired session when we had a token.
    if (res.status === 401 && token) onUnauthorized()
    throw new ApiError(res.status, message)
  }
  return res.json() as Promise<T>
}

export const api = {
  authConfig: () => request<{ signup_enabled: boolean }>('/api/auth/config'),
  login: (email: string, password: string) =>
    request<TokenResponse>('/api/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) }),
  signup: (full_name: string, email: string, password: string) =>
    request<TokenResponse>('/api/auth/signup', { method: 'POST', body: JSON.stringify({ full_name, email, password }) }),
  me: () => request<TokenResponse['user']>('/api/auth/me'),
  summary: (days: number) => request<Summary>(`/api/dashboard/summary?days=${days}`),
  leads: (params: Record<string, string | number | undefined>) => {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== '') qs.set(k, String(v))
    return request<LeadPage>(`/api/leads?${qs}`)
  },
  lead: (id: number) => request<LeadDetail>(`/api/leads/${id}`),
  acknowledge: (id: number) => request<LeadDetail>(`/api/leads/${id}/acknowledge`, { method: 'POST' }),
  estimateSent: (id: number, amount: number) =>
    request<LeadDetail>(`/api/leads/${id}/estimate`, { method: 'POST', body: JSON.stringify({ amount }) }),
  jobCompleted: (id: number) => request<LeadDetail>(`/api/leads/${id}/complete`, { method: 'POST' }),
  customerCalled: (id: number) => request<LeadDetail>(`/api/leads/${id}/called`, { method: 'POST' }),
  customerReplied: (id: number) => request<LeadDetail>(`/api/leads/${id}/replied`, { method: 'POST' }),
  campaigns: () => request<Campaign[]>('/api/campaigns'),
  campaignPreview: (season: string) => request<CampaignPreview>(`/api/campaigns/preview?season=${season}`),
  startCampaign: (season: string) => request<Campaign>('/api/campaigns', { method: 'POST', body: JSON.stringify({ season }) }),
  runFollowups: () => request<FollowupRun>('/api/followups/run', { method: 'POST' }),
  unsubscribeInfo: (token: string) => request<UnsubscribeInfo>(`/api/public/unsubscribe/${token}`),
  unsubscribe: (token: string) => request<UnsubscribeInfo>(`/api/public/unsubscribe/${token}`, { method: 'POST' }),
  resubscribe: (token: string) => request<UnsubscribeInfo>(`/api/public/unsubscribe/${token}/resubscribe`, { method: 'POST' }),
  crmStatus: () => request<CrmStatus>('/api/crm/status'),
  crmSyncAll: () => request<{ queued: number }>('/api/crm/sync', { method: 'POST' }),
  syncLeadToCrm: (id: number) => request<LeadDetail>(`/api/leads/${id}/crm-sync`, { method: 'POST' }),
  simulateLead: (opts: DemoLeadOptions) =>
    request<IntakeResult>('/api/leads/demo', { method: 'POST', body: JSON.stringify(opts) }),
  bookingInfo: (token: string) => request<BookingInfo>(`/api/public/booking/${token}`),
  bookingSlots: (token: string) => request<SlotsResponse>(`/api/public/booking/${token}/slots`),
  book: (token: string, starts_at: string) =>
    request<BookingInfo>(`/api/public/booking/${token}/book`, { method: 'POST', body: JSON.stringify({ starts_at }) }),
  cancelBooking: (token: string) => request<BookingInfo>(`/api/public/booking/${token}/cancel`, { method: 'POST' }),
  processNew: () => request<{ processed: number }>('/api/leads/process-new', { method: 'POST' }),
  board: () => request<Board>('/api/pipeline'),
  estimates: () => request<EstimateList>('/api/estimates'),
  callbacks: () => request<CallbackRow[]>('/api/callbacks'),
  emergencies: () => request<EmergencyRow[]>('/api/emergencies'),
  errors: () => request<ErrorReport>('/api/errors'),
  retryEmail: (id: number) => request<{ resolved: boolean; message: string }>(`/api/errors/emails/${id}/retry`, { method: 'POST' }),
  retryStuckLead: (id: number) => request<{ resolved: boolean; message: string }>(`/api/errors/leads/${id}/process`, { method: 'POST' }),
  settings: () => request<AppSettings>('/api/settings'),
  saveBusinessHours: (b: BusinessHours) => request<AppSettings>('/api/settings/business-hours', { method: 'PUT', body: JSON.stringify(b) }),
  saveReplyTemplate: (t: ReplyTemplate) => request<AppSettings>('/api/settings/reply-template', { method: 'PUT', body: JSON.stringify(t) }),
  saveOnCall: (o: Pick<OnCall, 'default_rep_id' | 'schedule'>) => request<AppSettings>('/api/settings/on-call', { method: 'PUT', body: JSON.stringify(o) }),
}
