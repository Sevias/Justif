import { useSyncExternalStore } from 'react'

/** Minimal hash router: "#/doc/<id>" opens a document, anything else is the inbox. */
export type Route = { name: 'inbox' } | { name: 'document'; id: string }

function parse(hash: string): Route {
  const m = /^#\/doc\/([\w-]+)$/.exec(hash)
  return m ? { name: 'document', id: m[1] } : { name: 'inbox' }
}

function subscribe(cb: () => void) {
  window.addEventListener('hashchange', cb)
  return () => window.removeEventListener('hashchange', cb)
}

export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash)
  return parse(hash)
}

export function go(route: Route) {
  window.location.hash = route.name === 'document' ? `#/doc/${route.id}` : ''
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
