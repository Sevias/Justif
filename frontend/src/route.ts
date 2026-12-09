import { useSyncExternalStore } from 'react'
import { type Filters, filtersToQuery, parseFilters } from './filters.ts'

/**
 * Minimal hash router. "#/doc/<id>" opens a document; anything else is the inbox,
 * whose filters live in the query part ("#/?type=receipt&month=2026-11&view=cards")
 * so a view can be bookmarked, reloaded, and found again after opening a document.
 */
export type Route = { name: 'inbox'; filters: Filters } | { name: 'document'; id: string } | { name: 'bank' } | { name: 'profile' }

function parse(hash: string): Route {
  const m = /^#\/doc\/([\w-]+)$/.exec(hash)
  if (m) return { name: 'document', id: m[1] }
  if (hash.startsWith('#/banque')) return { name: 'bank' }
  if (hash.startsWith('#/profil')) return { name: 'profile' }
  const q = hash.indexOf('?')
  return { name: 'inbox', filters: parseFilters(q >= 0 ? hash.slice(q + 1) : '') }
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
  if (!/^#\/(doc\/|banque|profil)/.test(h)) lastInboxHash = h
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
