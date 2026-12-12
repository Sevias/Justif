export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`/api${path}`, {
    credentials: 'same-origin',
    ...init,
    headers: typeof init.body === 'string' ? { 'Content-Type': 'application/json', ...init.headers } : init.headers,
  })
  if (!res.ok) {
    let message = `Erreur ${res.status}`
    try {
      const body = (await res.json()) as { detail?: unknown }
      if (typeof body.detail === 'string') message = body.detail
      // Validation errors: a list; show the first message ("Value error, IBAN invalide").
      else if (Array.isArray(body.detail) && typeof body.detail[0]?.msg === 'string')
        message = String(body.detail[0].msg).replace(/^Value error, /, '')
    } catch {
      // body was not JSON; keep the generic message
    }
    throw new ApiError(res.status, message)
  }
  return (res.status === 204 ? undefined : await res.json()) as T
}

export interface Me {
  email: string
  role: string
  organization: { id: string; name: string; country: string }
}

export interface DocumentSummary {
  id: string
  /** Other documents with the same date and total (probably the same receipt twice). */
  same_as?: string[]
  status: string
  original_filename: string | null
  created_at: string
  supplier_name: string | null
  date: string | null
  total: string | null
  currency: string | null
  doc_type: string | null
  category: string | null
  to_check: number
  has_thumbnail: boolean
  image_version?: number
  paid_by?: string | null
  mixed?: boolean
  pro_total?: string | null
  owed_to_me?: string | null // paid personally: the company owes this back
  owed_by_me?: string | null // personal part paid by the company
  paid_on?: string | null // booking date of the matched bank or card movement
  reimbursed?: boolean
  source?: string
  source_detail?: string | null
}

export interface MailInfo {
  enabled: boolean
  address: string | null
  senders: string[]
}

export interface MailLog {
  sender: string
  subject: string | null
  status: string
  detail: string | null
  document_count: number
  created_at: string
}

export type Point = [number, number]

/** A receipt row with an amount, which can be ticked as professional. */
export interface ReceiptItem {
  row: number
  text: string
  amount: string
  box: Box
}

export interface ProSplit {
  mode: 'lines' | 'manual'
  lines: { page: number; row: number; rate: string | null; amount: string; text: string }[]
  total: string
  vat: { rate: string; base: string; vat: string }[]
  manual_rate: string | null
}

export interface SplitIn {
  mode: 'lines' | 'manual'
  lines?: { page: number; row: number; rate: string | null }[]
  total?: string
  rate?: string | null
}

export type Box = [number, number, number, number]

export interface ExtractedField {
  value: string | null
  confidence: number
  method: 'rule' | 'memory' | 'computed' | 'user'
  page_index: number | null
  bbox: Box | null
}

export interface VatLine {
  rate: string
  base: string | null
  vat: string | null
  confidence?: number
  page_index?: number | null
  bbox?: Box | null
}

export interface DocumentDetail extends DocumentSummary {
  error: string | null
  content_type: string | null
  fields: Record<string, ExtractedField>
  vat_lines: VatLine[]
  pages: {
    index: number
    width: number
    height: number
    clean_method: string | null
    crop?: Point[] | null // corners of the cleaned image on the original photo
    version?: number
    items?: ReceiptItem[]
  }[]
  pro_split?: ProSplit | null
}

export interface UploadResult {
  id: string
  original_filename: string | null
  duplicate: boolean
  kind?: 'document' | 'statement'
}

export interface Option {
  value: string
  label: string
  hint: string | null
}

export interface Options {
  doc_types: Option[]
  payment_methods: Option[]
  paid_by?: Option[]
  categories: Option[]
}

export interface DocumentPatch {
  fields?: Record<string, string | null>
  vat_lines?: VatLine[]
  split?: SplitIn | null
  validate?: boolean
}

// ------------------------------------------------------------------ profile

export interface Profile {
  email: string
  role: 'owner' | 'member' | 'accountant'
  created_at: string
  other_sessions: number
  organization_name: string
  organization_vat: string | null
  country: string
  members: { email: string; role: string }[]
}

export interface MailSender {
  id: number
  address: string
  account_email: string
  created_at: string
}

export const account = {
  profile: () => request<Profile>('/auth/profile'),
  changePassword: (current_password: string, new_password: string) =>
    request<Profile>('/auth/password', { method: 'PUT', body: JSON.stringify({ current_password, new_password }) }),
  closeOtherSessions: () => request<Profile>('/auth/sessions/close-others', { method: 'POST' }),
  updateOrganization: (name: string, vat_number: string | null) =>
    request<Profile>('/auth/organization', { method: 'PUT', body: JSON.stringify({ name, vat_number }) }),
}

// ------------------------------------------------------------------ banking

export interface Account {
  id: string
  name: string
  kind: 'bank' | 'credit_card'
  iban: string | null
  last4: string | null
  settles_to: string | null
  transaction_count: number
  last_movement: string | null
}

export type AccountIn = Pick<Account, 'name' | 'kind' | 'iban' | 'last4' | 'settles_to'>

export interface Statement {
  id: string
  account_id: string | null
  filename: string | null
  format: 'camt053' | 'csv' | 'card_pdf'
  status: 'pending' | 'done' | 'failed'
  error: string | null
  period_start: string | null
  period_end: string | null
  total: string | null
  transaction_count: number
}

export interface LinkedDoc {
  id: string
  status: 'suggested' | 'confirmed'
  score: number
  supplier_name: string | null
  date: string | null
  total: string | null
  owed_to_me: string | null
}

export interface Transaction {
  id: string
  account_id: string
  booking_date: string
  amount: string
  currency: string
  description: string
  counterparty: string | null
  card_last4: string | null
  kind: 'payment' | 'card_settlement' | 'reimbursement' | 'income' | 'other'
  status: 'open' | 'matched' | 'ignored' | 'internal'
  label?: string | null
  settles_statement_id: string | null
  links: LinkedDoc[]
}

// ------------------------------------------------------------ reconciliation

export type RecState = 'justified' | 'card' | 'suggested' | 'missing' | 'ignored' | 'internal' | 'income'

export interface RecDoc {
  id: string
  supplier_name: string | null
  date: string | null
  doc_number?: string | null
  total: string | null
  paid_by: string | null
  awaiting_statement?: boolean
  statement_until?: string | null
  reference_match?: boolean
  alternatives?: string[] // other totals read on the document: a person picks
  processing?: boolean
}

export interface RecLine {
  id: string
  date: string
  amount: string
  description: string
  state: RecState
  /** The confirmed receipts, else every possibility, best first. */
  docs: RecDoc[]
  kind?: string
  /** Documents someone said do not justify this movement. */
  rejected?: number
  label?: string | null
}

export interface RecCardBlock {
  statement_id: string
  card: string
  closing: string | null
  total: string | null
  settled: boolean
  lines: RecLine[]
}

export interface RecBankLine extends RecLine {
  account: string
  card: RecCardBlock | null
}

export interface RecMonthSummary {
  month: string
  bank: Partial<Record<RecState, number>>
  card: Partial<Record<RecState, number>>
  missing_amount: string
  card_unsettled: number
  orphan_docs: number
}

export interface RecMonth {
  month: string
  bank: RecBankLine[]
  card_unsettled: RecCardBlock[]
  orphan_docs: RecDoc[]
}

export const bank = {
  accounts: () => request<Account[]>('/bank/accounts'),
  createAccount: (a: AccountIn) => request<Account>('/bank/accounts', { method: 'POST', body: JSON.stringify(a) }),
  updateAccount: (id: string, a: AccountIn) =>
    request<Account>(`/bank/accounts/${id}`, { method: 'PUT', body: JSON.stringify(a) }),
  deleteAccount: (id: string) => request<void>(`/bank/accounts/${id}`, { method: 'DELETE' }),
  statements: () => request<Statement[]>('/bank/statements'),
  importFiles: (files: File[], accountId?: string) => {
    const form = new FormData()
    for (const f of files) form.append('files', f)
    if (accountId) form.append('account_id', accountId)
    return request<UploadResult[]>('/bank/statements', { method: 'POST', body: form })
  },
  transactions: () => request<Transaction[]>('/bank/transactions'),
  link: (id: string, documentIds: string[], kind?: 'payment' | 'reimbursement') =>
    request<Transaction>(`/bank/transactions/${id}/link`, {
      method: 'POST',
      body: JSON.stringify({ document_ids: documentIds, ...(kind ? { kind } : {}) }),
    }),
  unlink: (id: string, documentId: string) =>
    request<Transaction>(`/bank/transactions/${id}/links/${documentId}`, { method: 'DELETE' }),
  restoreRejected: (id: string) =>
    request<Transaction>(`/bank/transactions/${id}/rejections`, { method: 'DELETE' }),
  ignore: (id: string, ignored: boolean, label?: string) =>
    request<Transaction>(`/bank/transactions/${id}/ignore`, {
      method: 'POST',
      body: JSON.stringify({ ignored, label: label ?? null }),
    }),
  internal: (id: string, internal: boolean) =>
    request<Transaction>(`/bank/transactions/${id}/internal`, { method: 'POST', body: JSON.stringify({ internal }) }),
  labels: () => request<string[]>('/bank/labels'),
  reconciliation: () => request<RecMonthSummary[]>('/bank/reconciliation'),
  reconciliationMonth: (month: string) => request<RecMonth>(`/bank/reconciliation/${month}`),
  rematch: () => request<Record<string, number>>('/bank/match', { method: 'POST' }),
}

export const pdfUrl = (id: string) => `/api/documents/${id}/file`

export const pageUrl = (id: string, kind: 'display' | 'thumb' | 'original' | 'archive', index = 0, version = 0) =>
  `/api/documents/${id}/pages/${index}/${kind}${version ? `?v=${version}` : ''}`

export const api = {
  me: () => request<Me>('/auth/me'),
  login: (email: string, password: string) =>
    request<Me>('/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) }),
  logout: () => request<void>('/auth/logout', { method: 'POST' }),
  documents: () => request<DocumentSummary[]>('/documents'),
  document: (id: string) => request<DocumentDetail>(`/documents/${id}`),
  options: () => request<Options>('/documents/options'),
  mailInfo: () => request<MailInfo>('/mail/info'),
  mailSenders: () => request<MailSender[]>('/mail/senders'),
  addMailSender: (address: string) =>
    request<MailSender>('/mail/senders', { method: 'POST', body: JSON.stringify({ address }) }),
  removeMailSender: (id: number) => request<void>(`/mail/senders/${id}`, { method: 'DELETE' }),
  mailLog: () => request<MailLog[]>('/mail/messages'),
  upload: (files: File[]) => {
    const form = new FormData()
    for (const f of files) form.append('files', f)
    return request<UploadResult[]>('/documents', { method: 'POST', body: form })
  },
  /** Another photo of the same document: its verso, or its next page. */
  addPage: (id: string, file: File) => {
    const form = new FormData()
    form.append('file', file)
    return request<void>(`/documents/${id}/pages`, { method: 'POST', body: form })
  },
  update: (id: string, patch: DocumentPatch) =>
    request<DocumentDetail>(`/documents/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  reprocess: (id: string) => request<void>(`/documents/${id}/reprocess`, { method: 'POST' }),
  remove: (id: string) => request<void>(`/documents/${id}`, { method: 'DELETE' }),
  crop: (id: string, index: number, quad: Point[] | null) =>
    request<void>(`/documents/${id}/pages/${index}/crop`, { method: 'PUT', body: JSON.stringify({ quad }) }),
}

export interface ExportCategory {
  key: string
  label: string
  hint: string
}

export interface ExportSettings {
  account_map: Record<string, string>
  tax_map: Record<string, string>
  journal: string
}

export interface ExportSettingsOut extends ExportSettings {
  categories: ExportCategory[]
  rates: string[]
  columns_verified: boolean
}

export interface ExportAnomaly {
  code: string
  severity: 'error' | 'warning' | 'info'
  message: string
}

export interface ExportDoc {
  id: string
  date: string | null
  supplier: string
  number: string
  move_type: string
  currency: string
  total: string | null
  regime: string
  exported_at: string | null
  excluded: boolean
  anomalies: ExportAnomaly[]
}

export interface ExportTotals {
  ht: string
  vat: string
  ttc: string
  sans_detail_tva: string
}

export interface ExportPreview {
  count: number
  excluded: number
  totals: Record<string, ExportTotals>
  anomalies: Record<'error' | 'warning' | 'info', number>
  documents: ExportDoc[]
  columns_verified: boolean
}

export interface ExportBatch {
  id: string
  created_at: string
  period_start: string
  period_end: string
  document_count: number
  include_exported: boolean
  totals: Record<string, ExportTotals>
  filename: string
}

export interface ExportRange {
  start: string
  end: string
  includeExported: boolean
}

const rangeQuery = (r: ExportRange) =>
  new URLSearchParams({ start: r.start, end: r.end, include_exported: String(r.includeExported) }).toString()

export const accountingExport = {
  settings: () => request<ExportSettingsOut>('/export/settings'),
  saveSettings: (s: ExportSettings) =>
    request<ExportSettingsOut>('/export/settings', { method: 'PUT', body: JSON.stringify(s) }),
  preview: (r: ExportRange) => request<ExportPreview>(`/export/preview?${rangeQuery(r)}`),
  history: () => request<ExportBatch[]>('/export/history'),
  /** The ZIP, as a blob; `missing` counts files that could not be added. */
  download: async (r: ExportRange): Promise<{ blob: Blob; filename: string; missing: number }> => {
    const res = await fetch(`/api/export?${rangeQuery(r)}`, { method: 'POST', credentials: 'same-origin' })
    if (!res.ok) {
      let message = `Erreur ${res.status}`
      try {
        const body = (await res.json()) as { detail?: unknown }
        if (typeof body.detail === 'string') message = body.detail
      } catch {
        // not JSON
      }
      throw new ApiError(res.status, message)
    }
    const name = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') ?? '')?.[1]
    return {
      blob: await res.blob(),
      filename: name ?? 'export-odoo.zip',
      missing: Number(res.headers.get('X-Missing-Files') ?? 0),
    }
  },
}
