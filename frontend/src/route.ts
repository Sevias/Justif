import { useSyncExternalStore } from 'react'
import { type Filters, filtersToQuery, parseFilters } from './filters.ts'

/**
 * Minimal hash router. "#/doc/<id>" opens a document; anything else is the inbox,
 * whose filters live in the query part ("#/?type=receipt&month=2026-11&view=cards")
 * so a view can be bookmarked, reloaded, and found again after opening a document.
 */
export type Route =
  | { name: 'inbox'; filters: Filters }
  | { name: 'document'; id: string }
  | { name: 'bank' }
  | { name: 'reconciliation'; from: string | null; to: string | null; month: string | null }
  | { name: 'export' }
  | { name: 'export-guide' }
  | { name: 'profile' }

function parse(hash: string): Route {
  const m = /^#\/doc\/([\w-]+)$/.exec(hash)
  if (m) return { name: 'document', id: m[1] }
  if (hash.startsWith('#/banque')) return { name: 'bank' }
  if (hash.startsWith('#/reconciliation')) return parseReconciliation(hash)
  if (hash.startsWith('#/export/aide')) return { name: 'export-guide' }
  if (hash.startsWith('#/export')) return { name: 'export' }
  if (hash.startsWith('#/profil')) return { name: 'profile' }
  const q = hash.indexOf('?')
  return { name: 'inbox', filters: parseFilters(q >= 0 ? hash.slice(q + 1) : '') }
}

const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/

/** "#/reconciliation?du=2025-09&au=2026-08&mois=2025-10" (also the older "#/reconciliation/2025-10"). */
function parseReconciliation(hash: string): Route {
  const q = new URLSearchParams(hash.includes('?') ? hash.slice(hash.indexOf('?') + 1) : '')
  const valid = (v: string | null) => (v && MONTH.test(v) ? v : null)
  const legacy = /^#\/reconciliation\/(\d{4}-\d{2})/.exec(hash)?.[1] ?? null
  return { name: 'reconciliation', from: valid(q.get('du')), to: valid(q.get('au')), month: valid(q.get('mois')) ?? valid(legacy) }
}

/** Show a period and a month of the reconciliation (replaces the entry: no history per click). */
export function setReconciliation(from: string, to: string, month: string | null) {
  const q = new URLSearchParams({ du: from, au: to })
  if (month) q.set('mois', month)
  window.location.replace(`#/reconciliation?${q.toString()}`)
}

let lastInboxHash = ''

function subscribe(cb: () => void) {
  window.addEventListener('hashchange', cb)
  return () => window.removeEventListener('hashchange', cb)
}

/** Filters of the inbox the current document was opened from. */
export function inboxFilters(): Filters {
  const q = lastInboxHash.indexOf('?')
  return parseFilters(q >= 0 ? lastInboxHash.slice(q + 1) : '')
}

export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash)
  return parse(hash)
}

export function openDocument(id: string) {
  const h = window.location.hash
  if (!/^#\/(doc\/|banque|reconciliation|export|profil)/.test(h)) lastInboxHash = h
  window.location.hash = `#/doc/${id}`
}

/** Back to the inbox, with the filters it had when a document was opened. */
export function goInbox(reset = false) {
  window.location.hash = reset ? '#/' : lastInboxHash || '#/'
}

/** Replace the current filters (no new history entry per keystroke or click). */
export function setFilters(filters: Filters) {
  const query = filtersToQuery(filters)
  window.location.replace(query ? `#/?${query}` : '#/')
}

/** Kept for the records: never paired with a payment nor counted in the totals. */
export const ARCHIVE_TYPES = new Set(['contract', 'annual_accounts', 'tax_return'])

export const PROCESSING = new Set(['uploaded', 'processing'])

export const STATUS_LABELS: Record<string, string> = {
  uploaded: 'En file',
  processing: 'Lecture…',
  needs_review: 'À vérifier',
  validated: 'Validé',
  exported: 'Exporté',
  failed: 'Échec',
  duplicate: 'Doublon',
}

export function formatAmount(value: string | null, currency: string | null = 'EUR') {
  if (value === null) return null
  const n = Number(value)
  if (Number.isNaN(n)) return value
  return new Intl.NumberFormat('fr-LU', { style: 'currency', currency: currency ?? 'EUR' }).format(n)
}

export function formatDate(value: string | null) {
  if (!value) return null
  const d = new Date(`${value}T00:00:00`)
  return Number.isNaN(d.getTime()) ? value : d.toLocaleDateString('fr-LU')
}
