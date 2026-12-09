import type { DocumentSummary } from './api.ts'

export type FacetKey = 'month' | 'type' | 'cat' | 'paid' | 'status'
export const FACETS: FacetKey[] = ['month', 'type', 'cat', 'paid', 'status']
export type View = 'list' | 'cards'

export interface Filters {
  month: string[]
  type: string[]
  cat: string[]
  paid: string[]
  status: string[]
  q: string
  view: View
}

/** Value used for documents where the field is missing ("Sans date", "Non classé"). */
export const NONE = 'none'

export const EMPTY_FILTERS: Filters = { month: [], type: [], cat: [], paid: [], status: [], q: '', view: 'list' }

export function parseFilters(query: string): Filters {
  const p = new URLSearchParams(query)
  const list = (k: string) => (p.get(k) ?? '').split(',').filter(Boolean)
  return {
    month: list('month'),
    type: list('type'),
    cat: list('cat'),
    paid: list('paid'),
    status: list('status'),
    q: p.get('q') ?? '',
    view: p.get('view') === 'cards' ? 'cards' : 'list',
  }
}

export function filtersToQuery(f: Filters): string {
  const p = new URLSearchParams()
  for (const k of FACETS) if (f[k].length) p.set(k, f[k].join(','))
  if (f.q) p.set('q', f.q)
  if (f.view !== 'list') p.set('view', f.view)
  return p.toString().replaceAll('%2C', ',')
}

export function hasActiveFilters(f: Filters) {
  return FACETS.some((k) => f[k].length > 0) || f.q !== ''
}

export function facetValue(d: DocumentSummary, key: FacetKey): string {
  switch (key) {
    case 'month':
      return d.date ? d.date.slice(0, 7) : NONE
    case 'type':
      return d.doc_type ?? NONE
    case 'cat':
      return d.category ?? NONE
    case 'paid':
      return d.paid_by ?? NONE
    case 'status':
      return d.status === 'uploaded' ? 'processing' : d.status
  }
}

function norm(s: string) {
  return s.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase()
}

/** Does the document pass the filters? `skip` ignores one facet (for its option counts). */
export function matches(d: DocumentSummary, f: Filters, skip?: FacetKey): boolean {
  for (const k of FACETS) {
    if (k !== skip && f[k].length && !f[k].includes(facetValue(d, k))) return false
  }
  if (f.q) {
    const q = norm(f.q.trim()).replace(',', '.')
    const hay = norm(`${d.supplier_name ?? ''} ${d.original_filename ?? ''} ${d.total ?? ''}`)
    if (!hay.includes(q)) return false
  }
  return true
}

const MONTHS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre']

export function monthLabel(m: string) {
  if (m === NONE) return 'Sans date'
  const [y, mo] = m.split('-')
  return `${MONTHS[Number(mo) - 1] ?? mo} ${y}`
}

export function toggle(f: Filters, key: FacetKey, value: string): Filters {
  const cur = f[key]
  return { ...f, [key]: cur.includes(value) ? cur.filter((v) => v !== value) : [...cur, value] }
}

export function add(f: Filters, key: FacetKey, value: string): Filters {
  return f[key].includes(value) ? f : { ...f, [key]: [...f[key], value] }
}
