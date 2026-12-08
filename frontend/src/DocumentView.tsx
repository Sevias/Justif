import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import {
  type Box,
  type DocumentDetail,
  type ExtractedField,
  type Option,
  type Options,
  type VatLine,
  api,
  pageUrl,
  pdfUrl,
} from './api.ts'
import ConfidencePill from './Confidence.tsx'
import { PROCESSING, STATUS_LABELS, formatAmount, goInbox } from './route.ts'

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

interface FieldSpec {
  name: FieldName
  label: string
  input: 'text' | 'date' | 'amount' | 'select'
  options?: keyof Options
}

const FIELDS: FieldSpec[] = [
  { name: 'supplier_name', label: 'Fournisseur', input: 'text' },
  { name: 'date', label: 'Date', input: 'date' },
  { name: 'total', label: 'Total TTC', input: 'amount' },
  { name: 'category', label: 'Catégorie', input: 'select', options: 'categories' },
  { name: 'supplier_vat', label: 'N° TVA fournisseur', input: 'text' },
  { name: 'doc_number', label: 'N° de pièce', input: 'text' },
  { name: 'doc_type', label: 'Type', input: 'select', options: 'doc_types' },
  { name: 'payment_method', label: 'Paiement', input: 'select', options: 'payment_methods' },
  { name: 'currency', label: 'Devise', input: 'text' },
]

export default function DocumentView({ id }: { id: string }) {
  const doc = useQuery({
    queryKey: ['document', id],
    queryFn: () => api.document(id),
    refetchInterval: (q) => (q.state.data && PROCESSING.has(q.state.data.status) ? 1500 : false),
  })

  return (
    <>
      <p>
        <button className="link" onClick={() => goInbox()}>
          ← Boîte de réception
        </button>
      </p>
      {doc.isPending && <p className="muted">Chargement…</p>}
      {doc.error && <p className="error">{doc.error.message}</p>}
      {doc.data && PROCESSING.has(doc.data.status) && (
        <div className="card empty">
          <p>Lecture du justificatif en cours…</p>
          <p className="muted">Quelques secondes : les champs se rempliront automatiquement.</p>
        </div>
      )}
      {doc.data && !PROCESSING.has(doc.data.status) && (
        <Review key={`${doc.data.id}-${doc.data.status}`} doc={doc.data} />
      )}
    </>
  )
}

function Review({ doc }: { doc: DocumentDetail }) {
  const queryClient = useQueryClient()
  const options = useQuery({ queryKey: ['options'], queryFn: api.options, staleTime: Infinity })
  const initial = useMemo(() => valuesOf(doc), [doc])
  const [values, setValues] = useState(initial)
  const [vatLines, setVatLines] = useState<VatLine[]>(doc.vat_lines)
  const [focusState, setFocusState] = useState<{ page: number; box: Box } | null>(null)
  const [page, setPage] = useState(0)
  const setFocus = (box: Box | null, pageIndex?: number | null) => {
    if (box === null) return setFocusState(null)
    const p = pageIndex ?? 0
    setPage(p)
    setFocusState({ page: p, box })
  }
  const focus = focusState && focusState.page === page ? focusState.box : null
  const isPdf = doc.content_type === 'application/pdf'
  const [saved, setSaved] = useState(false)
  const [showOriginal, setShowOriginal] = useState(false)

  const changedFields = Object.fromEntries(
    Object.entries(values).filter(([k, v]) => v !== initial[k as FieldName]),
  ) as Record<string, string | null>
  const vatChanged = JSON.stringify(vatLines.map(stripLine)) !== JSON.stringify(doc.vat_lines.map(stripLine))
  const dirty = Object.keys(changedFields).length > 0 || vatChanged

  const refresh = (updated: DocumentDetail) => {
    queryClient.setQueryData(['document', doc.id], updated)
    void queryClient.invalidateQueries({ queryKey: ['documents'] })
  }
  const save = useMutation({
    mutationFn: (validate: boolean) =>
      api.update(doc.id, {
        fields: changedFields,
        ...(vatChanged ? { vat_lines: vatLines.map(stripLine) } : {}),
        validate,
      }),
    onSuccess: (updated, validate) => {
      refresh(updated)
      setSaved(true)
      if (validate) goInbox()
    },
  })
  const reprocess = useMutation({
    mutationFn: () => api.reprocess(doc.id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['document', doc.id] }),
  })
  const remove = useMutation({
    mutationFn: () => api.remove(doc.id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['documents'] })
      goInbox()
    },
  })

  const total = values.total ? Number(values.total.replace(',', '.')) : null
  const vatSum = vatLines.reduce((s, l) => s + Number(l.base ?? 0) + Number(l.vat ?? 0), 0)
  const gap = total !== null && vatLines.length > 0 ? Math.round((total - vatSum) * 100) / 100 : 0

  return (
    <div className="review">
      <section className="viewer card" aria-label="Image du justificatif">
        {doc.pages.length > 0 ? (
          <>
            <div className="viewer-bar">
              {isPdf ? (
                <span className="muted">PDF · {doc.pages.length} page{doc.pages.length > 1 ? 's' : ''}</span>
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
              <a className="download" href={isPdf ? pdfUrl(doc.id) : pageUrl(doc.id, 'archive', page)} download>
                {isPdf ? 'Télécharger le PDF' : 'Télécharger'}
              </a>
            </div>
            <div className="page">
              <img
                src={pageUrl(doc.id, showOriginal && !isPdf ? 'original' : 'display', page)}
                alt={doc.original_filename ?? 'Justificatif'}
              />
              {focus && (isPdf || !showOriginal) && <Highlight box={focus} />}
            </div>
          </>
        ) : (
          <p className="muted">Aucune image.</p>
        )}
      </section>

      <form
        className="fields card"
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate(true)
        }}
      >
        <div className="review-head">
          <h2>{values.supplier_name || doc.original_filename || 'Justificatif'}</h2>
          <span className={`badge ${doc.status}`}>{STATUS_LABELS[doc.status] ?? doc.status}</span>
        </div>
        {doc.status === 'failed' && (
          <p className="error" role="alert">
            {doc.error ?? 'La lecture a échoué.'}
          </p>
        )}

        {FIELDS.map((spec) => (
          <FieldInput
            key={spec.name}
            spec={spec}
            value={values[spec.name] ?? ''}
            field={values[spec.name] === initial[spec.name] ? doc.fields[spec.name] : edited(values[spec.name])}
            options={spec.options ? options.data?.[spec.options] : undefined}
            onChange={(v) => {
              setSaved(false)
              setValues((prev) => ({ ...prev, [spec.name]: v === '' ? null : v }))
            }}
            onFocus={() => setFocus(doc.fields[spec.name]?.bbox ?? null, doc.fields[spec.name]?.page_index)}
          />
        ))}

        <VatTable
          lines={vatLines}
          onChange={(lines) => {
            setSaved(false)
            setVatLines(lines)
          }}
          onFocus={setFocus}
        />
        {gap !== 0 && (
          <p className="warning" role="status">
            Les lignes de TVA ne correspondent pas au total : écart de {formatAmount(String(gap))}.
          </p>
        )}

        {save.error && <p className="error" role="alert">{save.error.message}</p>}
        {saved && !dirty && !save.isPending && <p className="muted" role="status">Enregistré.</p>}

        <div className="actions">
          <button type="submit" disabled={save.isPending}>
            Valider
          </button>
          <button type="button" className="secondary" disabled={!dirty || save.isPending} onClick={() => save.mutate(false)}>
            Enregistrer
          </button>
          <span className="spacer" />
          <button type="button" className="link" disabled={reprocess.isPending} onClick={() => reprocess.mutate()}>
            Relire
          </button>
          <button
            type="button"
            className="link danger"
            disabled={remove.isPending}
            onClick={() => {
              if (window.confirm('Supprimer ce justificatif ? L’original sera effacé.')) remove.mutate()
            }}
          >
            Supprimer
          </button>
        </div>
      </form>
    </div>
  )
}

function FieldInput({
  spec,
  value,
  field,
  options,
  onChange,
  onFocus,
}: {
  spec: FieldSpec
  value: string
  field: Pick<ExtractedField, 'value' | 'confidence' | 'method'> | undefined
  options: Option[] | undefined
  onChange: (v: string) => void
  onFocus: () => void
}) {
  const id = `field-${spec.name}`
  return (
    <div className="field">
      <div className="field-head">
        <label htmlFor={id}>{spec.label}</label>
        <ConfidencePill field={field} />
      </div>
      {spec.input === 'select' ? (
        <select id={id} value={value} onChange={(e) => onChange(e.target.value)} onFocus={onFocus}>
          <option value="">—</option>
          {options?.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
              {o.hint ? ` (${o.hint})` : ''}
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
  onChange,
  onFocus,
}: {
  lines: VatLine[]
  onChange: (lines: VatLine[]) => void
  onFocus: (box: Box | null, page?: number | null) => void
}) {
  const set = (i: number, key: 'rate' | 'base' | 'vat', v: string) =>
    onChange(lines.map((l, j) => (j === i ? { ...l, [key]: v === '' ? null : v.replace(',', '.'), confidence: 1 } : l)))
  return (
    <fieldset className="vat">
      <legend>TVA</legend>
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
              <tr key={i} onFocus={() => onFocus(l.bbox ?? null, l.page_index)}>
                {(['rate', 'base', 'vat'] as const).map((k) => (
                  <td key={k}>
                    <input
                      aria-label={`${k === 'rate' ? 'Taux' : k === 'base' ? 'Base' : 'TVA'} ligne ${i + 1}`}
                      inputMode="decimal"
                      value={l[k] ?? ''}
                      onChange={(e) => set(i, k, e.target.value)}
                    />
                  </td>
                ))}
                <td>
                  <ConfidencePill
                    field={{
                      value: l.base !== null && l.vat !== null ? 'x' : null,
                      confidence: l.confidence ?? 1,
                      method: l.confidence === 1 ? 'user' : 'rule',
                    }}
                  />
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
    </fieldset>
  )
}

function Highlight({ box }: { box: Box }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    ref.current?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
  }, [box])
  const [x0, y0, x1, y1] = box
  const pad = 0.006
  return (
    <div
      ref={ref}
      className="highlight"
      style={{
        left: `${(x0 - pad) * 100}%`,
        top: `${(y0 - pad) * 100}%`,
        width: `${(x1 - x0 + 2 * pad) * 100}%`,
        height: `${(y1 - y0 + 2 * pad) * 100}%`,
      }}
    />
  )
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
