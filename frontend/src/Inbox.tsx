import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useRef, useState } from 'react'
import { type DocumentSummary, type Options, api, pageUrl } from './api.ts'
import FilterBar, { type FacetSpec } from './FilterBar.tsx'
import { type FacetKey, type Filters, NONE, add, facetValue, matches, monthLabel } from './filters.ts'
import { PROCESSING, STATUS_LABELS, formatAmount, formatDate, openDocument, setFilters } from './route.ts'

const STATUS_FILTER_LABELS: Record<string, string> = {
  needs_review: 'À vérifier',
  processing: 'En cours de lecture',
  validated: 'Validé',
  exported: 'Exporté',
  failed: 'Échec',
}

function useFacets(options: Options | undefined): FacetSpec[] {
  return useMemo(() => {
    const label = (list: { value: string; label: string }[] | undefined, none: string) => (v: string) =>
      v === NONE ? none : (list?.find((o) => o.value === v)?.label ?? v)
    const order = (list: { value: string }[] | undefined) => list?.map((o) => o.value)
    return [
      { key: 'month', label: 'Période', labelOf: monthLabel },
      { key: 'type', label: 'Type', labelOf: label(options?.doc_types, 'Type inconnu'), order: order(options?.doc_types) },
      { key: 'cat', label: 'Catégorie', labelOf: label(options?.categories, 'Non classé'), order: order(options?.categories) },
      { key: 'paid', label: 'Payé par', labelOf: label(options?.paid_by, 'Non précisé'), order: order(options?.paid_by) },
      { key: 'status', label: 'Statut', labelOf: (v) => STATUS_FILTER_LABELS[v] ?? v, order: Object.keys(STATUS_FILTER_LABELS) },
    ]
  }, [options])
}

export default function Inbox({ filters }: { filters: Filters }) {
  const queryClient = useQueryClient()
  const documents = useQuery({
    queryKey: ['documents'],
    queryFn: api.documents,
    // Poll while the worker reads new documents.
    refetchInterval: (q) => (q.state.data?.some((d) => PROCESSING.has(d.status)) ? 1500 : false),
  })
  const options = useQuery({ queryKey: ['options'], queryFn: api.options, staleTime: Infinity })
  const facets = useFacets(options.data)
  const [notice, setNotice] = useState<string | null>(null)
  const upload = useMutation({
    mutationFn: api.upload,
    onSuccess: (results) => {
      const dup = results.filter((r) => r.duplicate).length
      const statements = results.filter((r) => r.kind === 'statement' && !r.duplicate).length
      setNotice(
        [
          dup && `${dup} fichier(s) déjà présent(s), ignoré(s).`,
          statements && `${statements} relevé(s) bancaire(s) importé(s) : voir l’onglet Banque.`,
        ]
          .filter(Boolean)
          .join(' ') || null,
      )
      void queryClient.invalidateQueries({ queryKey: ['documents'] })
    },
  })

  const all = documents.data ?? []
  const shown = all.filter((d) => matches(d, filters))
  const sum = shown.reduce((t, d) => t + (d.total && (d.currency ?? 'EUR') === 'EUR' ? Number(d.total) : 0), 0)
  const label = (key: FacetKey, v: string) => facets.find((f) => f.key === key)!.labelOf(v)
  const pick = (key: FacetKey, v: string) => setFilters(add(filters, key, v))

  return (
    <>
      <UploadBar onFiles={(files) => upload.mutate(files)} busy={upload.isPending} />
      <MailHint />
      {upload.isPending && <p className="muted">Envoi en cours…</p>}
      {upload.error && (
        <p className="error" role="alert">
          {upload.error.message}
        </p>
      )}
      {notice && (
        <p className="muted" role="status">
          {notice}
        </p>
      )}

      <div className="inbox-head">
        <h2>Boîte de réception</h2>
        {documents.data && (
          <span className="muted" role="status">
            {shown.length} justificatif{shown.length > 1 ? 's' : ''}
            {sum > 0 && ` · ${formatAmount(sum.toFixed(2))}`}
          </span>
        )}
      </div>
      <Reimbursements docs={shown} onShow={() => setFilters({ ...filters, paid: ['personal'] })} />
      {documents.isPending && <p className="muted">Chargement…</p>}
      {documents.error && <p className="error">{documents.error.message}</p>}
      {documents.data?.length === 0 && (
        <div className="empty card">
          <p>Aucun justificatif pour l’instant.</p>
          <p className="muted">Prends un ticket en photo ou ajoute des fichiers ci-dessus.</p>
        </div>
      )}
      {all.length > 0 && (
        <>
          <FilterBar docs={all} filters={filters} facets={facets} onChange={setFilters} />
          {shown.length === 0 && <div className="empty card muted">Aucun justificatif ne correspond à ces filtres.</div>}
          {filters.view === 'cards' ? (
            <CardsView docs={shown} label={label} pick={pick} />
          ) : (
            <ul className="doc-list">
              {shown.map((d) => (
                <DocumentRow key={d.id} doc={d} label={label} pick={pick} />
              ))}
            </ul>
          )}
        </>
      )}
    </>
  )
}

/** What the company owes for receipts paid personally, and the reverse. */
function Reimbursements({ docs, onShow }: { docs: DocumentSummary[]; onShow: () => void }) {
  const owed = docs.filter((d) => d.owed_to_me)
  const toMe = owed.reduce((t, d) => t + Number(d.owed_to_me), 0)
  const byMe = docs.reduce((t, d) => t + Number(d.owed_by_me ?? 0), 0)
  if (!owed.length && byMe === 0) return null
  return (
    <div className="reimburse card">
      {owed.length > 0 && (
        <span>
          Notes de frais : <strong>{formatAmount(toMe.toFixed(2))}</strong> à te rembourser par la société (
          {owed.length} justificatif{owed.length > 1 ? 's' : ''}){' '}
          <button type="button" className="link" onClick={onShow}>
            Voir
          </button>
        </span>
      )}
      {byMe > 0 && (
        <span>
          Achats perso payés par la société : <strong>{formatAmount(byMe.toFixed(2))}</strong> à lui rembourser
        </span>
      )}
    </div>
  )
}

type LabelFn = (key: FacetKey, v: string) => string
type PickFn = (key: FacetKey, v: string) => void

function UploadBar({ onFiles, busy }: { onFiles: (files: File[]) => void; busy: boolean }) {
  const camera = useRef<HTMLInputElement>(null)
  const picker = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)

  const take = (list: FileList | null) => {
    const files = Array.from(list ?? [])
    if (files.length) onFiles(files)
  }

  return (
    <div
      className={`upload card${dragging ? ' dragging' : ''}`}
      onDragOver={(e) => {
        e.preventDefault()
        setDragging(true)
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault()
        setDragging(false)
        take(e.dataTransfer.files)
      }}
    >
      <button type="button" disabled={busy} onClick={() => camera.current?.click()}>
        Prendre une photo
      </button>
      <button type="button" className="secondary" disabled={busy} onClick={() => picker.current?.click()}>
        Ajouter des fichiers
      </button>
      <span className="muted hint">ou glisse tes photos, PDF et relevés ici</span>
      <input
        ref={camera}
        type="file"
        accept="image/*"
        capture="environment"
        hidden
        data-testid="camera-input"
        onChange={(e) => {
          take(e.target.files)
          e.target.value = ''
        }}
      />
      <input
        ref={picker}
        type="file"
        accept="image/*,.heic,.heif,application/pdf,.pdf,.xml,.csv"
        multiple
        hidden
        data-testid="file-input"
        onChange={(e) => {
          take(e.target.files)
          e.target.value = ''
        }}
      />
    </div>
  )
}

const MAIL_STATUS: Record<string, string> = {
  accepted: 'reçu',
  no_attachment: 'aucune pièce jointe utilisable',
  unknown_sender: 'expéditeur non autorisé',
  not_authenticated: 'expéditeur non vérifié',
  error: 'erreur',
}

/** "Forward to ..." line, with the recent messages and why some were refused. */
function MailHint() {
  const info = useQuery({ queryKey: ['mail-info'], queryFn: api.mailInfo, staleTime: Infinity })
  const [open, setOpen] = useState(false)
  const log = useQuery({ queryKey: ['mail-log'], queryFn: api.mailLog, enabled: open })
  if (!info.data?.enabled || !info.data.address) return null
  return (
    <div className="mail-hint muted">
      <span>
        Par mail : transfère tes factures à <strong>{info.data.address}</strong> depuis{' '}
        {info.data.senders.join(' ou ')}.
      </span>{' '}
      <button type="button" className="link" aria-expanded={open} onClick={() => setOpen(!open)}>
        Derniers mails reçus
      </button>
      {open && (
        <ul className="mail-log">
          {log.data?.length === 0 && <li>Aucun mail reçu pour l’instant.</li>}
          {log.data?.map((m, i) => (
            <li key={i}>
              {formatDate(m.created_at.slice(0, 10))} · {m.subject ?? '(sans objet)'} ·{' '}
              <span className={m.status === 'accepted' ? 'ok' : 'warn'}>
                {MAIL_STATUS[m.status] ?? m.status}
                {m.status === 'accepted' && ` (${m.document_count} doc.)`}
              </span>
              {m.detail && <span> — {m.detail}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/** Date, type and category chips; each one filters on its value when clicked. */
function Chips({ doc, label, pick }: { doc: DocumentSummary; label: LabelFn; pick: PickFn }) {
  const month = facetValue(doc, 'month')
  const type = facetValue(doc, 'type')
  const cat = facetValue(doc, 'cat')
  return (
    <span className="chips">
      <button
        type="button"
        className={`chip date${month === NONE ? ' missing' : ''}`}
        title={`Filtrer : ${monthLabel(month)}`}
        onClick={() => pick('month', month)}
      >
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <rect x="3" y="5" width="18" height="16" rx="2" />
          <path d="M3 10h18M8 3v4M16 3v4" />
        </svg>
        {formatDate(doc.date) ?? 'Sans date'}
      </button>
      {type !== NONE && (
        <button type="button" className="chip type" title={`Filtrer : ${label('type', type)}`} onClick={() => pick('type', type)}>
          {label('type', type)}
        </button>
      )}
      <button
        type="button"
        className={`chip cat${cat === NONE ? ' missing' : ''}`}
        title={`Filtrer : ${label('cat', cat)}`}
        onClick={() => pick('cat', cat)}
      >
        {label('cat', cat)}
      </button>
      {doc.paid_by === 'personal' && (
        <button type="button" className="chip paid" title="Filtrer : payé par moi" onClick={() => pick('paid', 'personal')}>
          Note de frais
        </button>
      )}
      {doc.mixed && (
        <span className="chip mixed" title="Seule une partie est professionnelle">
          Mixte · pro {formatAmount(doc.pro_total ?? null)}
        </span>
      )}
    </span>
  )
}

function Thumb({ doc, className }: { doc: DocumentSummary; className: string }) {
  const busy = PROCESSING.has(doc.status)
  return doc.has_thumbnail ? (
    <img className={className} src={pageUrl(doc.id, 'thumb', 0, doc.image_version)} alt="" loading="lazy" />
  ) : (
    <span className={`${className} placeholder${busy ? ' busy' : ''}`} aria-hidden />
  )
}

function DocLink({ doc }: { doc: DocumentSummary }) {
  return (
    <a
      className="doc-link"
      href={`#/doc/${doc.id}`}
      onClick={(e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey) return
        e.preventDefault()
        openDocument(doc.id)
      }}
    >
      {doc.supplier_name ?? doc.original_filename ?? 'Sans nom'}
    </a>
  )
}

function Status({ doc }: { doc: DocumentSummary }) {
  return (
    <span className={`badge ${doc.status}`}>
      {doc.status === 'needs_review' && doc.to_check > 0 ? `À vérifier · ${doc.to_check}` : (STATUS_LABELS[doc.status] ?? doc.status)}
    </span>
  )
}

function DocumentRow({ doc, label, pick }: { doc: DocumentSummary; label: LabelFn; pick: PickFn }) {
  return (
    <li className="card doc">
      <Thumb doc={doc} className="thumb" />
      <span className="doc-main">
        <strong>
          <DocLink doc={doc} />
        </strong>
        <Chips doc={doc} label={label} pick={pick} />
      </span>
      <span className="doc-side">
        {doc.total && <span className="amount">{formatAmount(doc.total, doc.currency)}</span>}
        <Status doc={doc} />
      </span>
    </li>
  )
}

function CardsView({ docs, label, pick }: { docs: DocumentSummary[]; label: LabelFn; pick: PickFn }) {
  const groups = new Map<string, DocumentSummary[]>()
  for (const d of docs) {
    const m = facetValue(d, 'month')
    groups.set(m, [...(groups.get(m) ?? []), d])
  }
  const keys = [...groups.keys()].sort((a, b) => (a === NONE ? 1 : b === NONE ? -1 : b.localeCompare(a)))
  return (
    <>
      {keys.map((m) => {
        const items = groups.get(m)!
        const sum = items.reduce((t, d) => t + (d.total ? Number(d.total) : 0), 0)
        const todo = items.filter((d) => d.status === 'needs_review').length
        return (
          <section key={m} className="month-group" aria-label={monthLabel(m)}>
            <div className="month-head">
              <h3>{monthLabel(m)}</h3>
              <span className="muted">
                {items.length} justificatif{items.length > 1 ? 's' : ''}
                {sum > 0 && ` · ${formatAmount(sum.toFixed(2))}`}
                {todo > 0 && ` · ${todo} à vérifier`}
              </span>
            </div>
            <ul className="card-grid">
              {items.map((d) => (
                <li key={d.id} className="doc-card">
                  <div className="doc-card-img">
                    <Thumb doc={d} className="card-thumb" />
                    <Status doc={d} />
                  </div>
                  <div className="doc-card-body">
                    <div className="doc-card-title">
                      <strong>
                        <DocLink doc={d} />
                      </strong>
                      {d.total && <strong className="amount">{formatAmount(d.total, d.currency)}</strong>}
                    </div>
                    <Chips doc={d} label={label} pick={pick} />
                  </div>
                </li>
              ))}
            </ul>
          </section>
        )
      })}
    </>
  )
}
