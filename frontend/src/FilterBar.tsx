import { useEffect, useRef, useState } from 'react'
import type { DocumentSummary } from './api.ts'
import {
  type FacetKey,
  type Filters,
  type View,
  EMPTY_FILTERS,
  facetValue,
  hasActiveFilters,
  matches,
  toggle,
} from './filters.ts'

export interface FacetSpec {
  key: FacetKey
  label: string
  /** Display label for a value. */
  labelOf: (value: string) => string
  /** Preferred order of values; values not listed come after, in data order. */
  order?: string[]
}

export default function FilterBar({
  docs,
  filters,
  facets,
  onChange,
}: {
  docs: DocumentSummary[]
  filters: Filters
  facets: FacetSpec[]
  onChange: (f: Filters) => void
}) {
  const [open, setOpen] = useState<FacetKey | null>(null)
  const active = facets.flatMap((spec) =>
    filters[spec.key].map((value) => ({ spec, value, label: spec.labelOf(value) })),
  )

  return (
    <div className="filters">
      <div className="filter-row">
        <label className="search">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.5-3.5" />
          </svg>
          <input
            type="search"
            aria-label="Rechercher"
            placeholder="Fournisseur, montant…"
            value={filters.q}
            onChange={(e) => onChange({ ...filters, q: e.target.value })}
          />
        </label>
        <div className="facet-scroll">
          {facets.map((spec) => (
            <FacetMenu
              key={spec.key}
              spec={spec}
              docs={docs}
              filters={filters}
              open={open === spec.key}
              onOpen={(o) => setOpen(o ? spec.key : null)}
              onChange={onChange}
            />
          ))}
          <span className="spacer" />
          <ViewSwitch view={filters.view} onChange={(view) => onChange({ ...filters, view })} />
        </div>
      </div>
      {hasActiveFilters(filters) && (
        <div className="active-filters">
          {active.map(({ spec, value, label }) => (
            <button
              key={`${spec.key}:${value}`}
              type="button"
              className="active-chip"
              aria-label={`Retirer le filtre ${label}`}
              onClick={() => onChange(toggle(filters, spec.key, value))}
            >
              {label}
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" aria-hidden>
                <path d="M6 6l12 12M18 6 6 18" />
              </svg>
            </button>
          ))}
          <button
            type="button"
            className="link"
            onClick={() => onChange({ ...EMPTY_FILTERS, view: filters.view })}
          >
            Tout effacer
          </button>
        </div>
      )}
    </div>
  )
}

function FacetMenu({
  spec,
  docs,
  filters,
  open,
  onOpen,
  onChange,
}: {
  spec: FacetSpec
  docs: DocumentSummary[]
  filters: Filters
  open: boolean
  onOpen: (open: boolean) => void
  onChange: (f: Filters) => void
}) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open, onOpen])

  const selected = filters[spec.key]
  // Counts take the other filters into account, so each number is what you would get.
  const counts = new Map<string, number>()
  for (const d of docs) {
    if (!matches(d, filters, spec.key)) continue
    const v = facetValue(d, spec.key)
    counts.set(v, (counts.get(v) ?? 0) + 1)
  }
  const present = new Set([...counts.keys(), ...selected])
  const ordered = [
    ...(spec.order ?? []).filter((v) => present.has(v)),
    ...[...present].filter((v) => !(spec.order ?? []).includes(v)),
  ]
  const id = `facet-${spec.key}`

  return (
    <div className="facet" ref={ref} onKeyDown={(e) => e.key === 'Escape' && onOpen(false)}>
      <button
        type="button"
        className={`facet-button${selected.length ? ' on' : ''}`}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => onOpen(!open)}
      >
        {selected.length === 1 ? spec.labelOf(selected[0]) : spec.label}
        {selected.length > 1 && <span className="count-badge">{selected.length}</span>}
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>
      {open && (
        <>
          <div className="sheet-backdrop" onClick={() => onOpen(false)} aria-hidden />
          <div className="facet-pop" id={id} role="group" aria-label={spec.label}>
            <div className="facet-pop-head">
              <strong>{spec.label}</strong>
              <button type="button" className="link" onClick={() => onOpen(false)}>
                OK
              </button>
            </div>
            {ordered.length === 0 && <p className="muted facet-empty">Aucune valeur.</p>}
            {ordered.map((value) => {
              const on = selected.includes(value)
              return (
                <label key={value} className="facet-option">
                  <input type="checkbox" checked={on} onChange={() => onChange(toggle(filters, spec.key, value))} />
                  <span className="facet-label">{spec.labelOf(value)}</span>
                  <span className="muted facet-count">{counts.get(value) ?? 0}</span>
                </label>
              )
            })}
          </div>
        </>
      )}
    </div>
  )
}

function ViewSwitch({ view, onChange }: { view: View; onChange: (v: View) => void }) {
  return (
    <div className="toggle view-switch" role="group" aria-label="Affichage">
      <button type="button" aria-pressed={view === 'list'} onClick={() => onChange('list')}>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01" />
        </svg>
        Liste
      </button>
      <button type="button" aria-pressed={view === 'cards'} onClick={() => onChange('cards')}>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <rect x="3" y="3" width="7" height="7" rx="1" />
          <rect x="14" y="3" width="7" height="7" rx="1" />
          <rect x="3" y="14" width="7" height="7" rx="1" />
          <rect x="14" y="14" width="7" height="7" rx="1" />
        </svg>
        Cartes
      </button>
    </div>
  )
}
