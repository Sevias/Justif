import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import {
  type Box,
  type DocumentDetail,
  type DocumentSummary,
  type ExtractedField,
  type Option,
  type Point,
  type Options,
  type VatLine,
  api,
  pageUrl,
  pdfUrl,
} from './api.ts'
import ConfidencePill from './Confidence.tsx'
import ConfirmDialog from './ConfirmDialog.tsx'
import CropEditor from './CropEditor.tsx'
import { ItemMarks, SplitSection } from './ProSplit.tsx'
import { defaultRate, initialSplit, toPatch } from './splitState.ts'
import { confidenceLevel } from './confidenceLevel.ts'
import { matches } from './filters.ts'
import { PROCESSING, STATUS_LABELS, formatAmount, formatDate, goInbox, inboxFilters, openDocument } from './route.ts'

type FieldName =
  | 'supplier_name'
  | 'supplier_vat'
  | 'date'
  | 'doc_number'
  | 'total'
  | 'currency'
  | 'doc_type'
  | 'payment_method'
  | 'category'
  | 'paid_by'
  | 'card'

interface FieldSpec {
  name: FieldName
  label: string
  short: string // tag on the image
  input: 'text' | 'date' | 'amount' | 'select'
  options?: keyof Options
  main?: boolean // shown in "L'essentiel", the others under "Détails"
}

const FIELDS: FieldSpec[] = [
  { name: 'supplier_name', label: 'Fournisseur', short: 'Fournisseur', input: 'text', main: true },
  { name: 'date', label: 'Date', short: 'Date', input: 'date', main: true },
  { name: 'total', label: 'Total TTC', short: 'Total', input: 'amount', main: true },
  { name: 'category', label: 'Catégorie', short: 'Catégorie', input: 'select', options: 'categories', main: true },
  { name: 'paid_by', label: 'Payé par', short: 'Payé par', input: 'select', options: 'paid_by', main: true },
  { name: 'supplier_vat', label: 'N° TVA fournisseur', short: 'N° TVA', input: 'text' },
  { name: 'doc_number', label: 'N° de pièce', short: 'N° pièce', input: 'text' },
  { name: 'doc_type', label: 'Type', short: 'Type', input: 'select', options: 'doc_types' },
  { name: 'payment_method', label: 'Paiement', short: 'Paiement', input: 'select', options: 'payment_methods' },
  { name: 'currency', label: 'Devise', short: 'Devise', input: 'text' },
  { name: 'card', label: 'Carte (4 derniers chiffres)', short: 'Carte', input: 'text' },
]

const ZOOMS = [1, 1.5, 2, 3]
const SOURCES: Record<string, string> = { upload: 'ajout manuel', email: 'mail' }

type FieldInfo = Pick<ExtractedField, 'value' | 'confidence' | 'method'> | undefined

/** A zone read on the image: a field or a VAT line, with its input to focus. */
interface Zone {
  key: string
  label: string
  inputId: string
  page: number
  box: Box
  level: string
  detail: boolean
}

export default function DocumentView({ id }: { id: string }) {
  const doc = useQuery({
    queryKey: ['document', id],
    queryFn: () => api.document(id),
    refetchInterval: (q) => (q.state.data && PROCESSING.has(q.state.data.status) ? 1500 : false),
  })
  const queue = useReviewQueue(id)

  return (
    <div className="review-screen">
      <div className="review-nav">
        <button className="link" onClick={() => goInbox()}>
          ← Boîte de réception
        </button>
        <span className="spacer" />
        {queue.total > 0 && (
          <span className="muted">
            À vérifier · {queue.position ? `${queue.position} sur ${queue.total}` : queue.total}
          </span>
        )}
        <button
          type="button"
          className="icon-btn"
          aria-label="Justificatif précédent"
          disabled={!queue.prev}
          onClick={() => queue.prev && openDocument(queue.prev)}
        >
          ‹
        </button>
        <button
          type="button"
          className="icon-btn"
          aria-label="Justificatif suivant"
          disabled={!queue.next}
          onClick={() => queue.next && openDocument(queue.next)}
        >
          ›
        </button>
      </div>
      {doc.isPending && <p className="muted">Chargement…</p>}
      {doc.error && <p className="error">{doc.error.message}</p>}
      {doc.data && PROCESSING.has(doc.data.status) && (
        <div className="card empty">
          {doc.data.pages.length > 0 ? (
            <p>Recadrage en cours…</p>
          ) : (
            <>
              <p>Lecture du justificatif en cours…</p>
              <p className="muted">Quelques secondes : les champs se rempliront automatiquement.</p>
            </>
          )}
        </div>
      )}
      {doc.data && !PROCESSING.has(doc.data.status) && (
        <Review key={`${doc.data.id}-${doc.data.status}`} doc={doc.data} queue={queue} />
      )}
    </div>
  )
}

interface Queue {
  total: number
  position: number | null
  prev: string | null
  next: string | null
}

/** Documents still to check, in the order and with the filters of the inbox. */
function useReviewQueue(id: string): Queue {
  const list = useQuery({ queryKey: ['documents'], queryFn: api.documents })
  return useMemo(() => {
    const filters = inboxFilters()
    const todo = (list.data ?? []).filter(
      (d: DocumentSummary) => (d.status === 'needs_review' && matches(d, filters)) || d.id === id,
    )
    const i = todo.findIndex((d) => d.id === id)
    const others = todo.filter((d) => d.id !== id && d.status === 'needs_review')
    const isTodo = i >= 0 && todo[i].status === 'needs_review'
    return {
      total: others.length + (isTodo ? 1 : 0),
      position: isTodo ? todo.slice(0, i + 1).filter((d) => d.status === 'needs_review').length : null,
      prev: i > 0 ? todo[i - 1].id : null,
      // After the last one, go back to the first one still waiting.
      next: (i >= 0 ? todo.slice(i + 1).find((d) => d.status === 'needs_review')?.id : null) ?? others[0]?.id ?? null,
    }
  }, [list.data, id])
}

function Review({ doc, queue }: { doc: DocumentDetail; queue: Queue }) {
  const queryClient = useQueryClient()
  const options = useQuery({ queryKey: ['options'], queryFn: api.options, staleTime: Infinity })
  const initial = useMemo(() => valuesOf(doc), [doc])
  const [values, setValues] = useState(initial)
  const [vatLines, setVatLines] = useState<VatLine[]>(doc.vat_lines)
  const [active, setActive] = useState<string | null>(null)
  const [page, setPage] = useState(0)
  const [zoom, setZoom] = useState(0)
  const [showZones, setShowZones] = useState(true)
  const initialSplitState = useMemo(() => initialSplit(doc), [doc])
  const [split, setSplit] = useState(initialSplitState)
  const splitPatch = toPatch(split)
  const splitChanged = JSON.stringify(splitPatch) !== JSON.stringify(toPatch(initialSplitState))
  const ticking = split.mode === 'lines'
  const [saved, setSaved] = useState(false)
  const [showOriginal, setShowOriginal] = useState(false)
  const isPdf = doc.content_type === 'application/pdf'
  const validated = doc.status === 'validated' || doc.status === 'exported'
  const [cropping, setCropping] = useState(false)
  const current = doc.pages.find((p) => p.index === page)

  const fieldInfo = (name: FieldName): FieldInfo =>
    values[name] === initial[name] ? doc.fields[name] : edited(values[name])
  const needsCheck = (f: FieldInfo, name: string) =>
    ['check', 'doubt'].includes(confidenceLevel(f, validated, name).key)
  const detailsToCheck = FIELDS.filter((f) => !f.main && needsCheck(fieldInfo(f.name), f.name)).length
  const [detailsOpen, setDetailsOpen] = useState(() => detailsToCheck > 0)
  const toCheck = FIELDS.filter((f) => needsCheck(fieldInfo(f.name), f.name)).length

  // Several totals read (one per page): highlighted until a person sets the total.
  const alternatives = (doc.fields.total_alternatives?.value ?? '').split(', ').filter(Boolean)
  const ambiguousTotals =
    validated || doc.fields.total?.method === 'user' || alternatives.length === 0
      ? []
      : [doc.fields.total?.value ?? '', ...alternatives].filter(Boolean)
  const ambiguousSum = ambiguousTotals.reduce((sum, a) => sum + Number(a), 0).toFixed(2)

  const zones: Zone[] = [
    ...FIELDS.flatMap((spec) => {
      const f = doc.fields[spec.name]
      if (!f?.bbox) return []
      return [
        {
          key: spec.name,
          label: spec.short,
          inputId: `field-${spec.name}`,
          page: f.page_index ?? 0,
          box: f.bbox,
          level: confidenceLevel(fieldInfo(spec.name), validated, spec.name).key,
          detail: !spec.main,
        },
      ]
    }),
    ...vatLines.flatMap((l, i) =>
      l.bbox
        ? [
            {
              key: `vat-${i}`,
              label: vatLines.length > 1 ? `TVA ${i + 1}` : 'TVA',
              inputId: `vat-${i}-base`,
              page: l.page_index ?? 0,
              box: l.bbox,
              level: confidenceLevel(vatInfo(l), validated, 'vat').key,
              detail: false,
            },
          ]
        : [],
    ),
  ]
  // Clicking a zone focuses its input; a detail field may first need its section opened.
  const pendingFocus = useRef<string | null>(null)
  useEffect(() => {
    if (pendingFocus.current) {
      document.getElementById(pendingFocus.current)?.focus()
      pendingFocus.current = null
    }
  })
  const pickZone = (z: Zone) => {
    const input = document.getElementById(z.inputId)
    if (input) return input.focus()
    pendingFocus.current = z.inputId
    setDetailsOpen(true)
  }
  const focusOn = (key: string) => {
    setActive(key)
    const z = zones.find((x) => x.key === key)
    if (z) setPage(z.page)
  }

  const changedFields = Object.fromEntries(
    Object.entries(values).filter(([k, v]) => v !== initial[k as FieldName]),
  ) as Record<string, string | null>
  const vatChanged = JSON.stringify(vatLines.map(stripLine)) !== JSON.stringify(doc.vat_lines.map(stripLine))
  const dirty = Object.keys(changedFields).length > 0 || vatChanged || splitChanged

  const save = useMutation({
    mutationFn: (validate: boolean) =>
      api.update(doc.id, {
        fields: changedFields,
        ...(vatChanged ? { vat_lines: vatLines.map(stripLine) } : {}),
        ...(splitChanged ? { split: splitPatch } : {}),
        validate,
      }),
    onSuccess: (updated, validate) => {
      queryClient.setQueryData(['document', doc.id], updated)
      void queryClient.invalidateQueries({ queryKey: ['documents'] })
      setSaved(true)
      if (validate) {
        if (queue.next) openDocument(queue.next)
        else goInbox()
      }
    },
  })
  // The new crop is rendered by the worker: the document shows as processing meanwhile.
  // Unsaved edits are saved first, so they survive the reload.
  const crop = useMutation({
    mutationFn: async (quad: Point[] | null) => {
      if (dirty)
        await api.update(doc.id, {
          fields: changedFields,
          ...(vatChanged ? { vat_lines: vatLines.map(stripLine) } : {}),
          ...(splitChanged ? { split: splitPatch } : {}),
        ...(splitChanged ? { split: splitPatch } : {}),
          validate: false,
        })
      await api.crop(doc.id, page, quad)
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['document', doc.id] }),
  })
  const reprocess = useMutation({
    mutationFn: () => api.reprocess(doc.id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['document', doc.id] }),
  })
  const [confirmDelete, setConfirmDelete] = useState(false)
  const remove = useMutation({
    mutationFn: () => api.remove(doc.id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['documents'] })
      if (queue.next) openDocument(queue.next)
      else goInbox()
    },
  })

  // J / K: next / previous document, when not typing in a field.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      if (e.ctrlKey || e.metaKey || e.altKey || t?.closest('input, select, textarea, [contenteditable]')) return
      if (document.querySelector('[role="alertdialog"]')) return
      const target = e.key === 'j' ? queue.next : e.key === 'k' ? queue.prev : null
      if (target) openDocument(target)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [queue.next, queue.prev])

  const total = values.total ? Number(values.total.replace(',', '.')) : null
  const vatSum = vatLines.reduce((s, l) => s + Number(l.base ?? 0) + Number(l.vat ?? 0), 0)
  const gap = total !== null && vatLines.length > 0 ? Math.round((total - vatSum) * 100) / 100 : 0

  const fieldInput = (spec: FieldSpec) => (
    <FieldInput
      key={spec.name}
      spec={spec}
      validated={validated}
      value={values[spec.name] ?? ''}
      field={fieldInfo(spec.name)}
      options={spec.options ? options.data?.[spec.options] : undefined}
      onChange={(v) => {
        setSaved(false)
        setValues((prev) => ({ ...prev, [spec.name]: v === '' ? null : v }))
      }}
      onFocus={() => focusOn(spec.name)}
    />
  )
  const receivedOn = formatDate(doc.created_at.slice(0, 10))
  const received = [
    receivedOn && `reçu le ${receivedOn}`,
    isPdf ? 'PDF' : 'photo',
    doc.source && SOURCES[doc.source] ? `par ${SOURCES[doc.source]}` : null,
  ]
    .filter(Boolean)
    .join(' · ')

  return (
    <>
    <form
      className="review"
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate(true)
      }}
    >
      <section className="viewer card" aria-label="Image du justificatif">
        {cropping && current ? (
          <CropEditor
            src={pageUrl(doc.id, 'original', page)}
            initial={current.crop}
            busy={crop.isPending}
            onApply={(quad) => crop.mutate(quad)}
            onCancel={() => setCropping(false)}
          />
        ) : doc.pages.length > 0 ? (
          <>
            <div className="viewer-bar">
              {isPdf ? (
                <span className="muted">
                  PDF · {doc.pages.length} page{doc.pages.length > 1 ? 's' : ''}
                </span>
              ) : (
                <div className="toggle" role="group" aria-label="Version de l’image">
                  <button type="button" aria-pressed={!showOriginal} onClick={() => setShowOriginal(false)}>
                    Nettoyée
                  </button>
                  <button type="button" aria-pressed={showOriginal} onClick={() => setShowOriginal(true)}>
                    Photo d’origine
                  </button>
                </div>
              )}
              {doc.pages.length > 1 && (
                <div className="toggle" role="group" aria-label="Page">
                  {doc.pages.map((p) => (
                    <button
                      key={p.index}
                      type="button"
                      aria-pressed={p.index === page}
                      aria-label={`Page ${p.index + 1}`}
                      onClick={() => setPage(p.index)}
                    >
                      {p.index + 1}
                    </button>
                  ))}
                </div>
              )}
              <span className="spacer" />
              {!isPdf && (
                <button
                  type="button"
                  className="icon-btn text"
                  title="Recadrer, redresser ou pivoter la photo"
                  onClick={() => setCropping(true)}
                >
                  Recadrer
                </button>
              )}
              <button
                type="button"
                className="icon-btn text"
                aria-pressed={showZones}
                title="Afficher les zones lues"
                onClick={() => setShowZones(!showZones)}
              >
                Zones
              </button>
              <button
                type="button"
                className="icon-btn"
                aria-label="Dézoomer"
                disabled={zoom === 0}
                onClick={() => setZoom(zoom - 1)}
              >
                −
              </button>
              <span className="zoom-level">{Math.round(ZOOMS[zoom] * 100)} %</span>
              <button
                type="button"
                className="icon-btn"
                aria-label="Zoomer"
                disabled={zoom === ZOOMS.length - 1}
                onClick={() => setZoom(zoom + 1)}
              >
                +
              </button>
              <a
                className="icon-btn"
                href={isPdf ? pdfUrl(doc.id) : pageUrl(doc.id, 'archive', page, current?.version)}
                download
                aria-label={isPdf ? 'Télécharger le PDF' : 'Télécharger'}
                title={isPdf ? 'Télécharger le PDF' : 'Télécharger l’image nettoyée'}
              >
                ↓
              </a>
            </div>
            <div className="page-scroll">
              <div className="page" style={{ width: `${ZOOMS[zoom] * 100}%` }}>
                <img
                  src={
                    showOriginal && !isPdf
                      ? pageUrl(doc.id, 'original', page)
                      : pageUrl(doc.id, 'display', page, current?.version)
                  }
                  alt={doc.original_filename ?? 'Justificatif'}
                />
                {(isPdf || !showOriginal) && ticking && (
                  <ItemMarks
                    doc={doc}
                    page={page}
                    split={split}
                    onToggle={(key) => {
                      setSaved(false)
                      const lines = { ...split.lines }
                      if (key in lines) delete lines[key]
                      else lines[key] = defaultRate(doc)
                      setSplit({ ...split, lines })
                    }}
                  />
                )}
                {(isPdf || !showOriginal) &&
                  !ticking &&
                  zones
                    .filter((z) => z.page === page && (showZones || z.key === active))
                    .map((z) => (
                      <ZoneMark key={z.key} zone={z} active={z.key === active} onPick={() => pickZone(z)} />
                    ))}
              </div>
            </div>
          </>
        ) : (
          <p className="muted">Aucune image.</p>
        )}
      </section>

      <div className="fields">
        <div className="card review-head">
          <div className="review-title">
            <h2>{values.supplier_name || doc.original_filename || 'Justificatif'}</h2>
            <span className={`badge ${doc.status}`}>{STATUS_LABELS[doc.status] ?? doc.status}</span>
          </div>
          <p className="muted">
            {validated
              ? 'Vérifié et validé'
              : toCheck > 0
                ? `${toCheck} champ${toCheck > 1 ? 's' : ''} à vérifier`
                : 'Tout semble bon'}{' '}
            · {received}
          </p>
          {ambiguousTotals.length > 0 && (
            <p className="warning ambiguous" role="alert">
              Plusieurs totaux lus sur ce justificatif :{' '}
              {ambiguousTotals.map((a) => formatAmount(a)).join(' · ')}. Un virement peut payer l’un
              d’eux, ou leur somme ({formatAmount(ambiguousSum)}). Vérifiez le total avant de le
              rapprocher.
            </p>
          )}
          {doc.source === 'email' && doc.source_detail && <p className="muted small">{doc.source_detail}</p>}
          {doc.paid_on && (
            <p className="paid-note">
              <a href="#/banque">Payé le {formatDate(doc.paid_on)}</a> : mouvement bancaire rapproché.
            </p>
          )}
          {doc.reimbursed && <p className="paid-note">Note de frais remboursée par la société.</p>}
          {doc.status === 'failed' && (
            <p className="error" role="alert">
              {doc.error ?? 'La lecture a échoué.'}
            </p>
          )}
          {doc.status !== 'failed' && doc.error && <p className="warning">{doc.error}</p>}
        </div>

        <section className="card group" aria-labelledby="essentials">
          <h3 id="essentials">L’essentiel</h3>
          <div className="field-grid">{FIELDS.filter((f) => f.main).map(fieldInput)}</div>
        </section>

        <section className="card group" aria-labelledby="vat-title">
          <div className="group-head">
            <h3 id="vat-title">TVA</h3>
            {vatLines.length > 0 && gap === 0 && <span className="check-ok">✓ Base + TVA = total</span>}
          </div>
          <VatTable
            lines={vatLines}
            validated={validated}
            onChange={(lines) => {
              setSaved(false)
              setVatLines(lines)
            }}
            onFocus={(i) => focusOn(`vat-${i}`)}
          />
          {gap !== 0 && (
            <p className="warning" role="status">
              Les lignes de TVA ne correspondent pas au total : écart de {formatAmount(String(gap))}.
            </p>
          )}
        </section>

        <SplitSection
          doc={doc}
          split={split}
          total={total}
          paidBy={values.paid_by}
          onChange={(next) => {
            setSaved(false)
            if (next.mode === 'lines') setShowOriginal(false)
            setSplit(next)
          }}
        />

        <section className="card group details">
          <button
            type="button"
            className="details-toggle"
            aria-expanded={detailsOpen}
            onClick={() => setDetailsOpen(!detailsOpen)}
          >
            <h3>Détails</h3>
            <span className="muted">
              {detailsToCheck > 0 ? `${detailsToCheck} à vérifier` : 'N° TVA, pièce, type, paiement, devise'}
            </span>
            <span aria-hidden="true">{detailsOpen ? '▴' : '▾'}</span>
          </button>
          {detailsOpen && <div className="field-grid">{FIELDS.filter((f) => !f.main).map(fieldInput)}</div>}
        </section>

        {crop.error && (
          <p className="error" role="alert">
            {crop.error.message}
          </p>
        )}
        {save.error && (
          <p className="error" role="alert">
            {save.error.message}
          </p>
        )}
      </div>

      <div className="review-bar">
        <button type="button" className="link" disabled={reprocess.isPending} onClick={() => reprocess.mutate()}>
          Relire
        </button>
        <span className="spacer" />
        {saved && !dirty && !save.isPending ? (
          <span className="muted" role="status">
            Enregistré.
          </span>
        ) : (
          <span className="muted shortcuts">Entrée = valider · J / K = suivant / précédent</span>
        )}
        <button type="button" className="secondary" disabled={!dirty || save.isPending} onClick={() => save.mutate(false)}>
          Enregistrer
        </button>
        <button type="button" className="link danger" disabled={remove.isPending} onClick={() => setConfirmDelete(true)}>
          Supprimer
        </button>
        <button type="submit" disabled={save.isPending}>
          {queue.next ? 'Valider et suivant →' : 'Valider'}
        </button>
      </div>
      {remove.error && (
        <p className="error" role="alert">
          {remove.error.message}
        </p>
      )}
    </form>
    {confirmDelete && (
      <ConfirmDialog
        title="Supprimer ce justificatif ?"
        confirmLabel="Supprimer définitivement"
        danger
        pending={remove.isPending}
        onCancel={() => setConfirmDelete(false)}
        onConfirm={() => {
          setConfirmDelete(false)
          remove.mutate()
        }}
      >
        <p>Le fichier original et toutes ses données seront effacés. Cette action est irréversible.</p>
      </ConfirmDialog>
    )}
    </>
  )
}

function FieldInput({
  spec,
  value,
  field,
  options,
  validated,
  onChange,
  onFocus,
}: {
  spec: FieldSpec
  value: string
  field: FieldInfo
  options: Option[] | undefined
  validated: boolean
  onChange: (v: string) => void
  onFocus: () => void
}) {
  const id = `field-${spec.name}`
  const level = confidenceLevel(field, validated, spec.name).key
  return (
    <div className={`field level-${level}`}>
      <div className="field-head">
        <label htmlFor={id}>{spec.label}</label>
        <ConfidencePill field={field} name={spec.name} validated={validated} />
      </div>
      {spec.input === 'select' ? (
        <select id={id} value={value} onChange={(e) => onChange(e.target.value)} onFocus={onFocus}>
          <option value="">—</option>
          {options?.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      ) : (
        <input
          id={id}
          type={spec.input === 'date' ? 'date' : 'text'}
          inputMode={spec.input === 'amount' ? 'decimal' : undefined}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onFocus={onFocus}
        />
      )}
    </div>
  )
}

function VatTable({
  lines,
  validated,
  onChange,
  onFocus,
}: {
  lines: VatLine[]
  validated: boolean
  onChange: (lines: VatLine[]) => void
  onFocus: (index: number) => void
}) {
  const set = (i: number, key: 'rate' | 'base' | 'vat', v: string) =>
    onChange(lines.map((l, j) => (j === i ? { ...l, [key]: v === '' ? null : v.replace(',', '.'), confidence: 1 } : l)))
  return (
    <div className="vat">
      {lines.length === 0 && <p className="muted">Aucune ligne de TVA trouvée.</p>}
      {lines.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Taux %</th>
              <th>Base HT</th>
              <th>TVA</th>
              <th>
                <span className="visually-hidden">Confiance</span>
              </th>
              <th />
            </tr>
          </thead>
          <tbody>
            {lines.map((l, i) => (
              <tr key={i} onFocus={() => onFocus(i)}>
                {(['rate', 'base', 'vat'] as const).map((k) => (
                  <td key={k}>
                    <input
                      id={`vat-${i}-${k}`}
                      aria-label={`${k === 'rate' ? 'Taux' : k === 'base' ? 'Base' : 'TVA'} ligne ${i + 1}`}
                      inputMode="decimal"
                      value={l[k] ?? ''}
                      onChange={(e) => set(i, k, e.target.value)}
                    />
                  </td>
                ))}
                <td>
                  <ConfidencePill field={vatInfo(l)} name="vat" validated={validated} />
                </td>
                <td>
                  <button
                    type="button"
                    className="link danger"
                    aria-label={`Retirer la ligne ${i + 1}`}
                    onClick={() => onChange(lines.filter((_, j) => j !== i))}
                  >
                    ✕
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <button
        type="button"
        className="link"
        onClick={() => onChange([...lines, { rate: '17', base: null, vat: null, confidence: 1 }])}
      >
        + Ajouter une ligne
      </button>
    </div>
  )
}

/** Outline of a zone read on the image, with its tag; the active one scrolls into view. */
function ZoneMark({ zone, active, onPick }: { zone: Zone; active: boolean; onPick: () => void }) {
  const ref = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (active) ref.current?.scrollIntoView?.({ block: 'center', inline: 'nearest', behavior: 'smooth' })
  }, [active])
  const [x0, y0, x1, y1] = zone.box
  const pad = 0.004
  return (
    <button
      ref={ref}
      type="button"
      className={`zone ${zone.level}${active ? ' active' : ''}${y0 < 0.04 ? ' tag-below' : ''}`}
      aria-label={`Modifier : ${zone.label}`}
      onClick={onPick}
      style={{
        left: `${(x0 - pad) * 100}%`,
        top: `${(y0 - pad) * 100}%`,
        width: `${(x1 - x0 + 2 * pad) * 100}%`,
        height: `${(y1 - y0 + 2 * pad) * 100}%`,
      }}
    >
      <span className="zone-tag">{zone.label}</span>
    </button>
  )
}

function vatInfo(l: VatLine): FieldInfo {
  return {
    value: l.base !== null && l.vat !== null ? 'x' : null,
    confidence: l.confidence ?? 1,
    method: l.confidence === 1 ? 'user' : 'rule',
  }
}

function valuesOf(doc: DocumentDetail): Record<FieldName, string | null> {
  return Object.fromEntries(FIELDS.map((f) => [f.name, doc.fields[f.name]?.value ?? null])) as Record<
    FieldName,
    string | null
  >
}

function edited(value: string | null) {
  return { value, confidence: 1, method: 'user' as const }
}

function stripLine(l: VatLine): VatLine {
  return { rate: String(Number(l.rate)), base: l.base, vat: l.vat }
}
