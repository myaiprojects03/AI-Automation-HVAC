export interface User {
  id: number
  email: string
  full_name: string
  role: string
}

export interface TokenResponse {
  access_token: string
  user: User
}

export interface Rep {
  id: number
  name: string
  role: string
  is_on_call: boolean
}

export interface Contact {
  id: number
  first_name: string
  last_name: string
  full_name: string
  email: string | null
  phone: string | null
  address: string | null
  city: string | null
  state: string | null
  zip_code: string | null
  unsubscribed_at: string | null
}

export interface Activity {
  id: number
  type: string
  body: string
  created_at: string
}

export interface Lead {
  id: number
  source: string
  message: string
  service_type: string | null
  urgency: string | null
  is_emergency: boolean
  availability_note: string | null
  status: string
  first_response_at: string | null
  appointment_at: string | null
  estimate_amount: string | null
  estimate_sent_at: string | null
  completed_at: string | null
  created_at: string
  qualification_source: string | null
  in_service_area: boolean | null
  emergency_alerted_at: string | null
  acknowledged_at: string | null
  acknowledged_by: string | null
  escalated_at: string | null
  crm_sync_status: string | null
  crm_synced_at: string | null
  contact: Contact
  assigned_rep: Rep | null
}

export interface SentEmail {
  id: number
  kind: string
  to_email: string
  subject: string
  body_text: string
  status: string
  provider: string | null
  error: string | null
  created_at: string
  sent_at: string | null
}

export interface AppointmentItem {
  id: number
  starts_at: string
  ends_at: string
  status: string
  calendar_provider: string | null
  calendar_event_url: string | null
  reminder_24h_sent_at: string | null
  reminder_2h_sent_at: string | null
}

export interface LeadDetail extends Lead {
  booking_url: string
  crm_deal_id: string | null
  crm_url: string | null
  crm_sync_error: string | null
  crm_sync_attempts: number
  customer_replied_at: string | null
  next_followup: { label: string; due_at: string } | null
  activities: Activity[]
  emails: SentEmail[]
  appointments: AppointmentItem[]
}

export interface BookingInfo {
  first_name: string
  company_name: string
  timezone: string
  slot_minutes: number
  appointment: { starts_at: string; ends_at: string } | null
}

export interface SlotsResponse {
  timezone: string
  days: { date: string; slots: string[] }[]
}

export interface IntakeResult {
  lead: LeadDetail
  contact_was_existing: boolean
}

export interface DemoLeadOptions {
  emergency?: boolean
  no_email?: boolean
  returning_customer?: boolean
}

export interface LeadPage {
  items: Lead[]
  total: number
  limit: number
  offset: number
}

export interface Campaign {
  id: number
  key: string
  season: string
  name: string
  status: string
  sent_count: number
  remaining: number
  created_by: string | null
  created_at: string
  completed_at: string | null
}

export interface CampaignPreview {
  season: string
  name: string
  eligible: number
  already_started: boolean
}

export interface FollowupRun {
  nurture: number
  estimate_followup: number
  review_request: number
  campaign: number
}

export interface UnsubscribeInfo {
  first_name: string
  company_name: string
  unsubscribed: boolean
}

export interface CrmStatus {
  provider: string
  connected: boolean
  synced: number
  failed: number
  pending: number
}

export interface Summary {
  period_days: number
  total_leads: number
  new_leads: number
  emergency_leads: number
  unacknowledged_emergencies: number
  booked_appointments: number
  conversion_rate: number
  open_estimates: number
  open_estimates_value: string
  median_first_response_seconds: number | null
  callback_list: number
  by_source: Record<string, number>
  by_status: Record<string, number>
  weekly: { week_start: string; leads: number; booked: number }[]
}

export interface BoardCard {
  id: number
  customer: string
  city: string | null
  service_type: string | null
  urgency: string | null
  is_emergency: boolean
  source: string
  created_at: string
  appointment_at: string | null
  estimate_amount: string | null
  rep_name: string | null
}

export interface BoardColumn {
  stage: string
  total: number
  value: string
  cards: BoardCard[]
}

export interface Board {
  columns: BoardColumn[]
  card_limit: number
}

export interface EstimateRow {
  lead_id: number
  customer: string
  phone: string | null
  email: string | null
  service_type: string | null
  amount: string | null
  sent_at: string
  days_open: number
  rep_name: string | null
  follow_up: string
  follow_up_tone: 'ok' | 'warn' | 'stopped'
  next_due_at: string | null
  follow_ups_sent: number
  customer_replied: boolean
}

export interface EstimateList {
  items: EstimateRow[]
  total_value: string
}

export interface CallbackRow {
  lead_id: number
  customer: string
  phone: string | null
  city: string | null
  message: string
  service_type: string | null
  urgency: string | null
  is_emergency: boolean
  created_at: string
  rep_name: string | null
}

export interface EmergencyRow {
  lead_id: number
  customer: string
  city: string | null
  service_type: string | null
  created_at: string
  alerted_at: string | null
  escalated_at: string | null
}

export interface FailedEmail {
  id: number
  lead_id: number
  customer: string
  kind: string
  to_email: string
  error: string | null
  created_at: string
  auto_retry: boolean
}

export interface FailedSync {
  lead_id: number
  customer: string
  attempts: number
  error: string | null
  last_attempt_at: string | null
  gave_up: boolean
}

export interface StuckLead {
  lead_id: number
  customer: string
  created_at: string
  error: string | null
}

export interface ErrorReport {
  total: number
  emails: FailedEmail[]
  crm: FailedSync[]
  stuck: StuckLead[]
}

export interface BusinessHours {
  open_hour: number
  close_hour: number
  days: number[]
}

export interface ReplyTemplate {
  greeting: string
  normal: string
  urgent: string
}

export interface OnCall {
  default_rep_id: number | null
  schedule: Record<string, number | null>
  current_rep_id: number | null
}

export interface AppSettings {
  can_edit: boolean
  timezone: string
  business_hours: BusinessHours
  reply_template: ReplyTemplate
  reply_defaults: ReplyTemplate
  placeholders: string[]
  on_call: OnCall
  reps: Rep[]
}
