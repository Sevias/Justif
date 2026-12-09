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
  mailLog: () => request<MailLog[]>('/mail/messages'),
  upload: (files: File[]) => {
    const form = new FormData()
    for (const f of files) form.append('files', f)
    return request<UploadResult[]>('/documents', { method: 'POST', body: form })
  },
  update: (id: string, patch: DocumentPatch) =>
    request<DocumentDetail>(`/documents/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  reprocess: (id: string) => request<void>(`/documents/${id}/reprocess`, { method: 'POST' }),
  remove: (id: string) => request<void>(`/documents/${id}`, { method: 'DELETE' }),
  crop: (id: string, index: number, quad: Point[] | null) =>
    request<void>(`/documents/${id}/pages/${index}/crop`, { method: 'PUT', body: JSON.stringify({ quad }) }),
}
