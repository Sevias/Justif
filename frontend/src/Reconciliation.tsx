import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useContext, useEffect, useRef, useState } from 'react'
import { api, type RecBankLine, type RecCardBlock, type RecDoc, type RecLine, type RecMonth, type RecMonthSummary, type RecState, bank } from './api.ts'
import BankDetail from './BankDetail.tsx'
import { formatAmount, formatDate, openDocument, setReconciliation } from './route.ts'
import Scanner, { type ScannerHandle } from './Scanner.tsx'

/** Photograph the receipt of a movement, from its line. */
const ScanContext = createContext<(line: RecLine) => void>(() => {})

const linesOf = (d: RecMonth): RecLine[] => [
  ...d.bank.flatMap((b) => [b, ...(b.card?.lines ?? [])]),
  ...d.card_unsettled.flatMap((b) => b.lines),
]

/** Order of the bar segments: settled first, what is missing last. */
const STATES: { key: RecState; label: string }[] = [
  { key: 'justified', label: 'Ticket trouvé' },
  { key: 'card', label: 'Débit carte = relevé' },
  { key: 'ignored', label: 'Sans ticket (accepté)' },
  { key: 'internal', label: 'Transfert interne' },
  { key: 'suggested', label: 'Ticket à confirmer' },
  { key: 'missing', label: 'Ticket manquant' },
]

const MONTHS = ['janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.']
const LONG = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre']

const monthLabel = (key: string, long = false) => {
  const [y, m] = key.split('-').map(Number)
  return `${(long ? LONG : MONTHS)[m - 1]} ${y}`
}

/** "2026-03" shifted by n months. */
function shift(key: string, n: number): string {
  const [y, m] = key.split('-').map(Number)
  const i = y * 12 + (m - 1) + n
  return `${Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, '0')}`
}

/** Every month from `from` to `to`, both included. */
function span(from: string, to: string): string[] {
  const out: string[] = []
  for (let k = from; k <= to && out.length < 600; k = shift(k, 1)) out.push(k)
  return out
}

/** Share of the spending lines that are justified (a ticket, or accepted without one). */
function coverage(s: RecMonthSummary): { ok: number; need: number } {
  let ok = 0
  let need = 0
  for (const counts of [s.bank, s.card]) {
    for (const [state, n] of Object.entries(counts) as [RecState, number][]) {
      if (state === 'income' || state === 'card' || state === 'internal') continue
      need += n
      if (state === 'justified' || state === 'ignored') ok += n
    }
  }
  return { ok, need }
}

const todoOf = (s: RecMonthSummary) =>
  (s.bank.missing ?? 0) + (s.bank.suggested ?? 0) + (s.card.missing ?? 0) + (s.card.suggested ?? 0)

/** Bank and card counts together, for one bar per month. */
function merged(s: RecMonthSummary): Partial<Record<RecState, number>> {
  const out: Partial<Record<RecState, number>> = {}
  for (const counts of [s.bank, s.card])
    for (const [k, n] of Object.entries(counts) as [RecState, number][]) out[k] = (out[k] ?? 0) + n
  return out
}

/**
 * A period (12 months by default, as the URL says), its balance, the list of its months
 * and, beside it, the month being worked on: each bank movement with what justifies it,
 * the monthly card debit opening onto its card statement and that statement's tickets.
 */
export default function Reconciliation({ from, to, month }: { from: string | null; to: string | null; month: string | null }) {
  const summary = useQuery({ queryKey: ['rec'], queryFn: bank.reconciliation })
  const months = summary.data ?? []
  const byMonth = new Map(months.map((m) => [m.month, m]))
  const keys = months.map((m) => m.month).sort()
  const latest = months.find((m) => Object.keys(m.bank).length > 0)?.month ?? keys[keys.length - 1]

  const stripRef = useRef<HTMLElement>(null)
  // On a narrow screen the months are a sideways strip: keep the open one in view,
  // without ever scrolling the page itself.
  useEffect(() => {
    const ul = stripRef.current?.querySelector('ul')
    const cur = ul?.querySelector<HTMLElement>('[aria-current="true"]')
    if (ul && cur && ul.scrollWidth > ul.clientWidth) ul.scrollLeft = cur.offsetLeft - ul.offsetLeft - 16
  })

  if (summary.isPending) return <p className="muted">Chargement…</p>
  if (!latest)
    return (
      <>
        <h2>Réconciliation</h2>
        <div className="card empty muted">Importe un relevé de compte (Banque) pour commencer.</div>
      </>
    )

  let end = to ?? latest
  let start = from ?? shift(end, -11)
  if (start > end) [start, end] = [end, start]
  const range = span(start, end)
  const withData = range.filter((k) => byMonth.get(k) && Object.keys(byMonth.get(k)!.bank).length > 0)
  const open = month && range.includes(month) ? month : (withData[withData.length - 1] ?? end)
  const go = (f: string, t: string, m: string | null) => setReconciliation(f, t, m)
  const inRange = range.map((k) => byMonth.get(k)).filter((m): m is RecMonthSummary => !!m)

  return (
    <>
      <PeriodBar first={keys[0] < start ? keys[0] : start} last={latest > end ? latest : end} latest={latest} from={start} to={end} go={go} />
      <Totals months={inRange} />
      <Legend />
      <div className="rc-layout">
        <nav className="rc-months" aria-label="Mois de la période" ref={stripRef}>
          <div className="rc-months-head" aria-hidden="true">
            <span>Mois</span>
            <span>Justifié · à traiter</span>
          </div>
          <ul>
            {[...range].reverse().map((k) => (
              <MonthRow key={k} id={k} summary={byMonth.get(k)} current={k === open} onPick={() => go(start, end, k)} />
            ))}
          </ul>
        </nav>
        <MonthDetail
          key={open}
          month={open}
          summary={byMonth.get(open)}
          prev={open > start ? () => go(start, end, shift(open, -1)) : null}
          next={open < end ? () => go(start, end, shift(open, 1)) : null}
        />
      </div>
    </>
  )
}

function PeriodBar(props: {
  first: string
  last: string
  latest: string
  from: string
  to: string
  go: (from: string, to: string, month: string | null) => void
}) {
  const { first, last, latest, from, to, go } = props
  const all = span(first, last)
  const year = latest.slice(0, 4)
  const shortcuts = [
    { label: '12 derniers mois', from: shift(latest, -11), to: latest },
    { label: 'Cette année', from: `${year}-01`, to: latest },
    { label: 'Année dernière', from: `${Number(year) - 1}-01`, to: `${Number(year) - 1}-12` },
  ]
  return (
    <div className="rc-period">
      <h2>Réconciliation</h2>
      <div className="rc-range" role="group" aria-label="Période">
        <label>
          Du
          <select value={from} onChange={(e) => go(e.target.value, e.target.value > to ? e.target.value : to, null)}>
            {all.map((k) => (
              <option key={k} value={k}>
                {monthLabel(k)}
              </option>
            ))}
          </select>
        </label>
        <span aria-hidden="true">→</span>
        <label>
          Au
          <select value={to} onChange={(e) => go(e.target.value < from ? e.target.value : from, e.target.value, null)}>
            {all.map((k) => (
              <option key={k} value={k}>
                {monthLabel(k)}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="rc-shortcuts">
        {shortcuts.map((s) => (
          <button
            key={s.label}
            type="button"
            aria-pressed={s.from === from && s.to === to}
            onClick={() => go(s.from, s.to, null)}
          >
            {s.label}
          </button>
        ))}
      </div>
    </div>
  )
}

function Totals({ months }: { months: RecMonthSummary[] }) {
  let ok = 0
  let need = 0
  let todo = 0
  let suggested = 0
  let missing = 0
  let settled = 0
  let unsettled = 0
  let orphans = 0
  const all: Partial<Record<RecState, number>> = {}
  for (const m of months) {
    const c = coverage(m)
    ok += c.ok
    need += c.need
    todo += todoOf(m)
    suggested += (m.bank.suggested ?? 0) + (m.card.suggested ?? 0)
    missing += Number(m.missing_amount)
    settled += m.bank.card ?? 0
    unsettled += m.card_unsettled
    orphans += m.orphan_docs
    for (const [k, n] of Object.entries(merged(m)) as [RecState, number][]) if (k !== 'card' && k !== 'income') all[k] = (all[k] ?? 0) + n
  }
  return (
    <div className="rc-totals">
      <div className="rc-total">
        <span className="muted small">Dépenses justifiées</span>
        <strong className={need && ok === need ? 'ok' : undefined}>{need ? `${Math.round((ok / need) * 100)} %` : '—'}</strong>
        <Bar counts={all} label="Période" />
        <span className="muted small">
          {ok} / {need} lignes
        </span>
      </div>
      <div className="rc-total">
        <span className="muted small">À traiter</span>
        <strong className={todo ? 'error' : 'ok'}>{todo}</strong>
        {suggested > 0 && <span className="muted small">dont {suggested} ticket{suggested > 1 ? 's' : ''} à confirmer</span>}
        <span className={missing > 0 ? 'error small' : 'muted small'}>{formatAmount(String(missing))} sans ticket</span>
      </div>
      <div className="rc-total">
        <span className="muted small">Débits carte = relevé</span>
        <strong className={unsettled ? 'error' : 'ok'}>
          {settled} / {settled + unsettled}
        </strong>
        <span className="muted small">{unsettled ? `${unsettled} relevé(s) sans débit trouvé` : 'chaque mois rapproché'}</span>
      </div>
      <div className="rc-total">
        <span className="muted small">Tickets sans paiement</span>
        <strong>{orphans}</strong>
        <span className="muted small">espèces, autre compte, ou relevé manquant</span>
      </div>
    </div>
  )
}

function Legend() {
  return (
    <ul className="rc-legend" aria-label="Légende">
      {STATES.map((s) => (
        <li key={s.key}>
          <span className={`rc-dot ${s.key}`} aria-hidden="true" /> {s.label}
        </li>
      ))}
    </ul>
  )
}

function Bar({ counts, label }: { counts: Partial<Record<RecState, number>>; label: string }) {
  const total = STATES.reduce((n, s) => n + (counts[s.key] ?? 0), 0)
  const detail = STATES.filter((s) => counts[s.key])
    .map((s) => `${counts[s.key]} ${s.label.toLowerCase()}`)
    .join(', ')
  return (
    <span className="rc-bar-track" title={`${label} : ${detail || 'rien'}`} aria-hidden="true">
      {STATES.map((s) =>
        counts[s.key] ? <span key={s.key} className={`rc-seg ${s.key}`} style={{ flexGrow: counts[s.key] }} /> : null,
      )}
      {total === 0 && <span className="rc-seg empty" />}
    </span>
  )
}

function MonthRow({ id, summary, current, onPick }: { id: string; summary?: RecMonthSummary; current: boolean; onPick: () => void }) {
  const c = summary ? coverage(summary) : { ok: 0, need: 0 }
  const todo = summary ? todoOf(summary) : 0
  const flags = summary ? [summary.card_unsettled > 0 && 'débit carte ?', summary.orphan_docs > 0 && `+${summary.orphan_docs} ticket(s)`].filter(Boolean) : []
  return (
    <li>
      <button type="button" className="rc-month-row" aria-current={current ? 'true' : undefined} onClick={onPick}>
        <span className="rc-month-line">
          <span className="rc-month-name">{monthLabel(id, true)}</span>
          <span className="rc-month-pct">{c.need ? `${Math.round((c.ok / c.need) * 100)} %` : '—'}</span>
          <span className={todo ? 'rc-badge todo' : 'rc-badge done'} aria-label={todo ? `${todo} à traiter` : 'rien à traiter'}>
            {todo || '✓'}
          </span>
        </span>
        {summary ? <Bar counts={merged(summary)} label={monthLabel(id, true)} /> : <span className="rc-bar-track" aria-hidden="true"><span className="rc-seg empty" /></span>}
        {flags.length > 0 && <span className="rc-flags">{flags.join(' · ')}</span>}
      </button>
    </li>
  )
}

const TODO: RecState[] = ['missing', 'suggested']

function MonthDetail({ month, summary, prev, next }: { month: string; summary?: RecMonthSummary; prev: (() => void) | null; next: (() => void) | null }) {
  const queryClient = useQueryClient()
  const detail = useQuery({
    queryKey: ['rec', month],
    queryFn: () => bank.reconciliationMonth(month),
    // A receipt just photographed is being read: its amount and supplier show up by themselves.
    refetchInterval: (q) =>
      q.state.data && linesOf(q.state.data).some((l) => l.docs.some((doc) => doc.processing)) ? 2000 : false,
  })
  const scanner = useRef<ScannerHandle>(null)
  const [scanning, setScanning] = useState<RecLine | null>(null)
  const scan = (line: RecLine) => {
    setScanning(line)
    scanner.current?.start() // in the tap itself, or the browser keeps the camera closed
  }
  const refresh = () => {
    for (const queryKey of [['rec'], ['bank'], ['documents']]) void queryClient.invalidateQueries({ queryKey })
  }
  // The months on either side are one click away: have them ready.
  useEffect(() => {
    for (const k of [shift(month, -1), shift(month, 1)])
      void queryClient.prefetchQuery({ queryKey: ['rec', k], queryFn: () => bank.reconciliationMonth(k), staleTime: 60_000 })
  }, [month, queryClient])
  const [onlyTodo, setOnlyTodo] = useState(false)
  const act = useMutation({
    mutationFn: (fn: () => Promise<unknown>) => fn(),
    onSuccess: refresh,
  })
  const title = monthLabel(month, true)
  const c = summary ? coverage(summary) : { ok: 0, need: 0 }
  const todo = summary ? todoOf(summary) : 0
  const income = summary ? (summary.bank.income ?? 0) + (summary.card.income ?? 0) : 0
  const d = detail.data
  const keep = (ln: RecLine) => !onlyTodo || TODO.includes(ln.state)
  const blockKeep = (b: RecCardBlock) => !onlyTodo || !b.settled || b.lines.some(keep)
  const rows = d ? d.bank.filter((b) => (b.card ? blockKeep(b.card) : keep(b))) : []

  return (
    <ScanContext.Provider value={scan}>
    <section className="rc-month" aria-label={title}>
      <div className={scanning ? 'rc-scan' : undefined}>
        <Scanner
          ref={scanner}
          open={scanning !== null}
          single
          title={scanning ? `Justificatif de ${formatAmount(scanning.amount)} du ${formatDate(scanning.date)}` : undefined}
          onNew={async (file) => {
            const [got] = await api.upload([file])
            await bank.link(scanning!.id, [got.id], 'payment')
            refresh()
            return got.id
          }}
          onAddFace={async (id, file) => {
            await api.addPage(id, file)
            refresh()
          }}
          onDone={() => setScanning(null)}
        />
      </div>
      <div className="rc-month-head card">
        <button type="button" className="rc-nav-btn" aria-label="Mois précédent" disabled={!prev} onClick={prev ?? undefined}>
          ‹
        </button>
        <h3>{title}</h3>
        <button type="button" className="rc-nav-btn" aria-label="Mois suivant" disabled={!next} onClick={next ?? undefined}>
          ›
        </button>
        <span className="rc-month-stats">
          {c.need} dépense{c.need > 1 ? 's' : ''} · <strong className="ok">{c.ok} justifiée{c.ok > 1 ? 's' : ''}</strong>
          {todo > 0 && (
            <>
              {' '}
              · <strong className="error">{todo} à traiter</strong>
            </>
          )}
          {income > 0 && ` · ${income} entrée${income > 1 ? 's' : ''}`}
        </span>
        <div className="toggle" role="group" aria-label="Afficher">
          <button type="button" aria-pressed={!onlyTodo} onClick={() => setOnlyTodo(false)}>
            Tout
          </button>
          <button type="button" aria-pressed={onlyTodo} onClick={() => setOnlyTodo(true)}>
            Ce qui manque
          </button>
        </div>
      </div>
      {!d && <p className="muted">Chargement…</p>}
      {act.error && (
        <p className="error" role="alert">
          {act.error.message}
        </p>
      )}
      {d && (
      <div className="rc-grid">
        <div className="rc-cols" aria-hidden="true">
          <span>Relevé de compte</span>
          <span>Relevé de carte</span>
          <span>Ticket</span>
        </div>
        {rows.map((b) => (
          <BankRow key={b.id} line={b} keep={keep} act={(fn) => act.mutate(fn)} />
        ))}
        {d.card_unsettled.filter(blockKeep).map((blk) => (
          <div key={blk.statement_id} className="rc-row">
            <div className="rc-cell rc-bank missing">
              <strong>Débit non trouvé</strong>
              <span className="muted small">Le relevé de compte qui paie cette carte n’est pas importé, ou le montant diffère.</span>
            </div>
            <CardLines block={blk} keep={keep} act={(fn) => act.mutate(fn)} />
          </div>
        ))}
        {d.orphan_docs.map((doc) => (
          <div key={doc.id} className="rc-row">
            <div className="rc-cell rc-bank muted small">{doc.awaiting_statement ? 'Paiement pas encore importé' : 'Aucun paiement trouvé'}</div>
            <div className="rc-right">
              <div className="rc-pair">
                <div className="rc-cell muted small">—</div>
                <div className="rc-cell rc-doc">
                  <DocChip doc={doc} />
                  <span className="muted small">
                    {doc.awaiting_statement
                      ? `Relevé de carte pas encore importé${doc.statement_until ? ` (dernier relevé : ${formatDate(doc.statement_until)})` : ''}`
                      : doc.paid_by === 'personal'
                        ? 'Payé personnellement'
                        : 'Payé en espèces, autre compte ?'}
                  </span>
                </div>
              </div>
            </div>
          </div>
        ))}
        {rows.length + d.card_unsettled.length + d.orphan_docs.length === 0 && (
          <p className="muted rc-empty">{onlyTodo ? 'Rien ne manque ce mois-ci.' : 'Aucun mouvement ce mois-ci.'}</p>
        )}
      </div>
      )}
    </section>
    </ScanContext.Provider>
  )
}

type Act = (fn: () => Promise<unknown>) => void

function BankRow({ line, keep, act }: { line: RecBankLine; keep: (l: RecLine) => boolean; act: Act }) {
  return (
    <div className="rc-row">
      <div className={`rc-cell rc-bank ${line.state}`}>
        <Movement line={line} />
        <span className="muted small">{line.account}</span>
      </div>
      {line.card ? (
        <CardLines block={line.card} keep={keep} act={act} debit={line.amount} />
      ) : (
        <div className="rc-right">
          <div className="rc-pair">
            <div className="rc-cell muted small">{line.state === 'income' ? '' : 'Paiement direct'}</div>
            <Justification line={line} act={act} />
          </div>
        </div>
      )}
    </div>
  )
}

function CardLines({ block, keep, act, debit }: { block: RecCardBlock; keep: (l: RecLine) => boolean; act: Act; debit?: string }) {
  const [open, setOpen] = useState(false)
  const lines = block.lines.filter(keep)
  const done = block.lines.filter((l) => l.state === 'justified' || l.state === 'ignored' || l.state === 'income').length
  const shown = open || lines.length <= 6 ? lines : lines.slice(0, 5)
  return (
    <div className="rc-right">
      <div className="rc-card-head">
        <strong>{block.card}</strong>
        <span className="muted small">
          relevé du {formatDate(block.closing)} · {formatAmount(block.total)}
          {debit && Number(block.total) === -Number(debit) && <span className="ok"> = débit ✓</span>}
        </span>
        <span className="small">
          {done}/{block.lines.length} lignes justifiées
        </span>
      </div>
      {shown.map((ln) => (
        <div key={ln.id} className="rc-pair">
          <div className={`rc-cell rc-card ${ln.state}`}>
            <Movement line={ln} />
          </div>
          <Justification line={ln} act={act} />
        </div>
      ))}
      {shown.length < lines.length && (
        <button type="button" className="link rc-more" onClick={() => setOpen(true)}>
          Voir les {lines.length - shown.length} autres lignes
        </button>
      )}
    </div>
  )
}

function Movement({ line }: { line: RecLine }) {
  const n = Number(line.amount)
  return (
    <span className="rc-mvt">
      <span className="tx-date">{formatDate(line.date)}</span>
      <BankDetail description={line.description} className="rc-desc" />
      <span className={`amount ${n > 0 ? 'in' : 'out'}`}>{formatAmount(line.amount)}</span>
    </span>
  )
}

function DocChip({ doc }: { doc: RecDoc }) {
  return (
    <button type="button" className="link rc-chip" onClick={() => openDocument(doc.id)}>
      {doc.supplier_name ?? 'Ticket'}
      {doc.date && ` · ${formatDate(doc.date)}`}
      {doc.doc_number && ` · ${doc.doc_number}`} · {formatAmount(doc.total)}
    </button>
  )
}

/** A movement without a receipt: accepted with a reason (reused for the next ones), or internal. */
function MissingActions({ line, act, cls }: { line: RecLine; act: Act; cls: string }) {
  const [asking, setAsking] = useState(false)
  const [text, setText] = useState('')
  const labels = useQuery({ queryKey: ['bank', 'labels'], queryFn: bank.labels })
  const reason = text.trim()
  const listId = `reasons-${line.id}`
  const scan = useContext(ScanContext)
  if (!asking)
    return (
      <div className={cls}>
        <strong className="error">Ticket manquant</strong>
        <button type="button" className="small-btn" onClick={() => scan(line)}>
          Prendre en photo
        </button>
        <button type="button" className="link small" onClick={() => setAsking(true)}>
          Pas de ticket attendu
        </button>
        <button type="button" className="link small" onClick={() => act(() => bank.internal(line.id, true))}>
          Transfert interne
        </button>
        <Restore line={line} act={act} />
      </div>
    )
  return (
    <div className={cls}>
      <form
        className="rc-reason"
        onSubmit={(e) => {
          e.preventDefault()
          if (reason) act(() => bank.ignore(line.id, true, reason))
        }}
      >
        <input
          list={listId}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Motif, ex. Frais bancaires"
          aria-label="Motif sans ticket"
          autoFocus
        />
        <datalist id={listId}>
          {(labels.data ?? []).map((l) => (
            <option key={l} value={l} />
          ))}
        </datalist>
        <button type="submit" className="small-btn" disabled={!reason}>
          Valider
        </button>
        <button type="button" className="link small" onClick={() => setAsking(false)}>
          Annuler
        </button>
      </form>
    </div>
  )
}

/** "Not this one": removed from the movement, and not proposed again. */
function Reject({ line, doc, act }: { line: RecLine; doc: RecDoc; act: Act }) {
  return (
    <button
      type="button"
      className="link small rc-reject"
      aria-label={`Infirmer ${doc.supplier_name ?? 'ce justificatif'}`}
      title="Ce justificatif ne correspond pas à ce mouvement"
      onClick={() => act(() => bank.unlink(line.id, doc.id))}
    >
      Infirmer
    </button>
  )
}

function Hints({ line, doc }: { line: RecLine; doc: RecDoc }) {
  return (
    <>
      {doc.processing && <span className="muted small">Lecture…</span>}
      {doc.reference_match && <span className="small ok">n° de référence trouvé</span>}
      {doc.alternatives?.length ? (
        <span className="ambiguous small" role="status">
          Plusieurs totaux : {doc.alternatives.map((a) => formatAmount(a)).join(' · ')}
        </span>
      ) : null}
      {doc.total !== null && Number(doc.total) !== -Number(line.amount) && (
        <span className="small error">montant différent</span>
      )}
    </>
  )
}

function Restore({ line, act }: { line: RecLine; act: Act }) {
  if (!line.rejected) return null
  return (
    <button type="button" className="link small" onClick={() => act(() => bank.restoreRejected(line.id))}>
      Rétablir {line.rejected > 1 ? `les ${line.rejected} infirmés` : 'l’infirmé'}
    </button>
  )
}

function Justification({ line, act }: { line: RecLine; act: Act }) {
  const cls = `rc-cell rc-doc ${line.state}`
  // Expense reports paid back by one transfer go together: they add up to it.
  const together = line.kind === 'reimbursement'
  switch (line.state) {
    case 'justified':
    case 'suggested': {
      const suggested = line.state === 'suggested'
      return (
        <div className={cls}>
          {suggested && !together && line.docs.length > 1 && (
            <span className="muted small">{line.docs.length} possibilités</span>
          )}
          {line.docs.length === 0 && 'Ticket'}
          <ul className="rc-docs">
            {line.docs.map((doc) => (
              <li key={doc.id}>
                <DocChip doc={doc} />
                {!together && <Hints line={line} doc={doc} />}
                {suggested && !together && (
                  <button
                    type="button"
                    className="small-btn"
                    onClick={() => act(() => bank.link(line.id, [doc.id], 'payment'))}
                  >
                    Confirmer
                  </button>
                )}
                <Reject line={line} doc={doc} act={act} />
              </li>
            ))}
          </ul>
          {suggested && together && (
            <button
              type="button"
              className="small-btn"
              onClick={() => act(() => bank.link(line.id, line.docs.map((d) => d.id), 'reimbursement'))}
            >
              Confirmer le remboursement
            </button>
          )}
          {suggested && <Restore line={line} act={act} />}
        </div>
      )
    }
    case 'missing':
      return <MissingActions line={line} act={act} cls={cls} />
    case 'ignored':
      return (
        <div className={cls}>
          <span className="muted small">{line.label ? `Sans ticket · ${line.label}` : 'Sans ticket'}</span>
          <button type="button" className="link small" onClick={() => act(() => bank.ignore(line.id, false))}>
            Annuler
          </button>
        </div>
      )
    case 'internal':
      return (
        <div className={cls}>
          <span className="muted small">Transfert interne</span>
          <button type="button" className="link small" onClick={() => act(() => bank.internal(line.id, false))}>
            Annuler
          </button>
        </div>
      )
    case 'income':
      return <div className={`${cls} muted small`}>Entrée d’argent</div>
    case 'card':
      return <div className={cls} />
  }
}
