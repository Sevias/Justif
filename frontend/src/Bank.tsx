import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import {
  type Account,
  type AccountIn,
  type DocumentSummary,
  type Statement,
  type Transaction,
  api,
  bank,
} from './api.ts'
import BankDetail from './BankDetail.tsx'
import { parseBankText } from './bankText.ts'
import { ARCHIVE_TYPES, formatAmount, formatDate, openDocument } from './route.ts'

type Tab = 'open' | 'matched' | 'ignored'

const TABS: { key: Tab; label: string }[] = [
  { key: 'open', label: 'À traiter' },
  { key: 'matched', label: 'Rapprochés' },
  { key: 'ignored', label: 'Sans justificatif' },
]

const FORMATS: Record<Statement['format'], string> = {
  camt053: 'CAMT.053',
  csv: 'CSV',
  card_pdf: 'Relevé de carte (PDF)',
}

interface BankFilters {
  q: string
  account: string
  direction: 'all' | 'in' | 'out'
  from: string
  to: string
}

const NO_FILTERS: BankFilters = { q: '', account: '', direction: 'all', from: '', to: '' }

const isFiltered = (f: BankFilters) =>
  f.q !== '' || f.account !== '' || f.direction !== 'all' || f.from !== '' || f.to !== ''

const foldText = (s: string) => s.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase()

function matchesFilters(tx: Transaction, f: BankFilters): boolean {
  if (f.account && tx.account_id !== f.account) return false
  const amount = Number(tx.amount)
  if (f.direction === 'in' && amount <= 0) return false
  if (f.direction === 'out' && amount >= 0) return false
  if (f.from && tx.booking_date < f.from) return false
  if (f.to && tx.booking_date > f.to) return false
  if (f.q) {
    // every word typed must appear somewhere in the movement (name, motif, amount)
    const text = foldText(`${tx.description} ${tx.counterparty ?? ''} ${tx.amount}`)
    if (!foldText(f.q).split(/\s+/).filter(Boolean).every((w) => text.includes(w))) return false
  }
  return true
}

function BankFilterBar({
  accounts,
  filters,
  onChange,
  shown,
  total,
}: {
  accounts: Account[]
  filters: BankFilters
  onChange: (f: BankFilters) => void
  shown: number
  total: number
}) {
  const active = isFiltered(filters)
  return (
    <div className="filters bank-filters">
      <div className="filter-row">
        <label className="search">
          <input
            type="search"
            aria-label="Rechercher un mouvement"
            placeholder="Nom, motif, montant…"
            value={filters.q}
            onChange={(e) => onChange({ ...filters, q: e.target.value })}
          />
        </label>
        <select aria-label="Compte des mouvements" value={filters.account} onChange={(e) => onChange({ ...filters, account: e.target.value })}>
          <option value="">Tous les comptes</option>
          {accounts.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name}
            </option>
          ))}
        </select>
        <select
          aria-label="Sens"
          value={filters.direction}
          onChange={(e) => onChange({ ...filters, direction: e.target.value as BankFilters['direction'] })}
        >
          <option value="all">Entrées et sorties</option>
          <option value="out">Sorties</option>
          <option value="in">Entrées</option>
        </select>
        <label className="muted small">
          Du{' '}
          <input type="date" aria-label="Du" value={filters.from} onChange={(e) => onChange({ ...filters, from: e.target.value })} />
        </label>
        <label className="muted small">
          au{' '}
          <input type="date" aria-label="Au" value={filters.to} onChange={(e) => onChange({ ...filters, to: e.target.value })} />
        </label>
        {active && (
          <button type="button" className="link" onClick={() => onChange(NO_FILTERS)}>
            Effacer les filtres
          </button>
        )}
      </div>
      {active && (
        <p className="muted small" role="status">
          {shown} sur {total} mouvement{total > 1 ? 's' : ''}
        </p>
      )}
    </div>
  )
}

/**
 * Bank and card movements of the company, paired with the documents: what is
 * matched, what needs a confirmation, what has no receipt yet. Accounts and imports.
 */
export default function Bank() {
  const queryClient = useQueryClient()
  const statements = useQuery({
    queryKey: ['bank', 'statements'],
    queryFn: bank.statements,
    refetchInterval: (q) => (q.state.data?.some((s) => s.status === 'pending') ? 1500 : false),
  })
  const importing = statements.data?.some((s) => s.status === 'pending') ?? false
  const accounts = useQuery({ queryKey: ['bank', 'accounts'], queryFn: bank.accounts })
  const txs = useQuery({
    queryKey: ['bank', 'transactions'],
    queryFn: bank.transactions,
    refetchInterval: importing ? 1500 : false,
  })
  const documents = useQuery({ queryKey: ['documents'], queryFn: api.documents })
  const [tab, setTab] = useState<Tab>('open')
  const [filters, setFilters] = useState<BankFilters>(NO_FILTERS)
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['bank'] })
    void queryClient.invalidateQueries({ queryKey: ['documents'] })
  }

  const all = txs.data ?? []
  const counts = Object.fromEntries(TABS.map((t) => [t.key, all.filter((x) => x.status === t.key).length]))
  const inTab = all.filter((x) => x.status === tab)
  const shown = inTab.filter((x) => matchesFilters(x, filters))
  const accountName = (id: string) => accounts.data?.find((a) => a.id === id)?.name ?? 'Compte'
  // Paid by the company, but no movement found: paid from another account, or missing.
  const unpaid = (documents.data ?? []).filter(
    (d) => d.status === 'validated' && d.paid_by !== 'personal' && !d.paid_on && d.total && !ARCHIVE_TYPES.has(d.doc_type ?? ''),
  )

  return (
    <>
      <div className="inbox-head">
        <h2>Banque</h2>
        {txs.data && (
          <span className="muted" role="status">
            {all.length} mouvement{all.length > 1 ? 's' : ''}
          </span>
        )}
      </div>
      <ImportBar accounts={accounts.data ?? []} onDone={refresh} />
      {importing && <p className="muted">Import en cours…</p>}
      <StatementErrors statements={statements.data ?? []} />

      {accounts.data?.length === 0 && !importing && (
        <div className="card empty">
          <p>Aucun compte pour l’instant.</p>
          <p className="muted">
            Importe un relevé de ton compte BIL (CAMT.053 ou CSV) ou de ta carte de crédit (PDF) : le compte est créé
            tout seul. Tu peux aussi le déclarer plus bas.
          </p>
        </div>
      )}

      {all.length > 0 && (
        <>
          <div className="toggle tabs" role="tablist" aria-label="Mouvements">
            {TABS.map((t) => (
              <button
                key={t.key}
                type="button"
                role="tab"
                aria-selected={tab === t.key}
                aria-pressed={tab === t.key}
                onClick={() => setTab(t.key)}
              >
                {t.label} ({counts[t.key]})
              </button>
            ))}
          </div>
          <BankFilterBar
            accounts={accounts.data ?? []}
            filters={filters}
            onChange={setFilters}
            shown={shown.length}
            total={inTab.length}
          />
          {shown.length === 0 && (
            <div className="card empty muted">
              {isFiltered(filters) ? 'Aucun mouvement ne correspond aux filtres.' : 'Rien ici.'}
            </div>
          )}
          <ul className="tx-list">
            {shown.map((tx) => (
              <TxRow
                key={tx.id}
                tx={tx}
                account={accountName(tx.account_id)}
                documents={documents.data ?? []}
                onChange={refresh}
              />
            ))}
          </ul>
        </>
      )}

      {unpaid.length > 0 && all.length > 0 && (
        <section className="card group unpaid">
          <h3>Justificatifs sans paiement trouvé ({unpaid.length})</h3>
          <p className="muted small">
            Validés, payés par la société, mais aucun mouvement ne correspond : payés depuis un autre compte, en
            espèces, ou relevé pas encore importé.
          </p>
          <ul>
            {unpaid.slice(0, 20).map((d) => (
              <li key={d.id}>
                <button type="button" className="link" onClick={() => openDocument(d.id)}>
                  {d.supplier_name ?? d.original_filename ?? 'Justificatif'}
                </button>{' '}
                <span className="muted">
                  {formatDate(d.date)} · {formatAmount(d.total, d.currency)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <Accounts accounts={accounts.data ?? []} onChange={refresh} />
      <Statements statements={statements.data ?? []} accountName={accountName} />
    </>
  )
}

function ImportBar({ accounts, onDone }: { accounts: Account[]; onDone: () => void }) {
  const picker = useRef<HTMLInputElement>(null)
  const [accountId, setAccountId] = useState('')
  const [notice, setNotice] = useState<string | null>(null)
  const upload = useMutation({
    mutationFn: (files: File[]) => bank.importFiles(files, accountId || undefined),
    onSuccess: (results) => {
      const dup = results.filter((r) => r.duplicate).length
      const docs = results.filter((r) => r.kind === 'document' && !r.duplicate).length
      setNotice(
        [
          dup && `${dup} fichier(s) déjà importé(s).`,
          docs && `${docs} PDF en cours de lecture : s’il s’agit d’un relevé de carte, il apparaîtra ici.`,
        ]
          .filter(Boolean)
          .join(' ') || null,
      )
      onDone()
    },
  })
  const take = (list: FileList | null) => {
    const files = Array.from(list ?? [])
    if (files.length) upload.mutate(files)
  }
  return (
    <div
      className="upload card"
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault()
        take(e.dataTransfer.files)
      }}
    >
      <button type="button" disabled={upload.isPending} onClick={() => picker.current?.click()}>
        Importer un relevé
      </button>
      <label className="muted hint">
        Compte{' '}
        <select value={accountId} onChange={(e) => setAccountId(e.target.value)}>
          <option value="">reconnu automatiquement</option>
          {accounts.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name}
            </option>
          ))}
        </select>
      </label>
      <span className="muted hint">CAMT.053, CSV ou relevé de carte PDF — aussi par glisser-déposer ou par mail</span>
      <input
        ref={picker}
        type="file"
        accept=".xml,.csv,.txt,.pdf,application/xml,text/csv,application/pdf"
        multiple
        hidden
        data-testid="statement-input"
        onChange={(e) => {
          take(e.target.files)
          e.target.value = ''
        }}
      />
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
    </div>
  )
}

function StatementErrors({ statements }: { statements: Statement[] }) {
  const failed = statements.filter((s) => s.status === 'failed')
  if (!failed.length) return null
  return (
    <div className="error-box" role="alert">
      {failed.map((s) => (
        <p key={s.id}>
          {s.filename ?? 'Relevé'} : {s.error ?? 'import impossible'}
        </p>
      ))}
    </div>
  )
}

function TxRow({
  tx,
  account,
  documents,
  onChange,
}: {
  tx: Transaction
  account: string
  documents: DocumentSummary[]
  onChange: () => void
}) {
  const act = useMutation({
    mutationFn: (fn: () => Promise<unknown>) => fn(),
    onSuccess: onChange,
  })
  const [picking, setPicking] = useState(false)
  const out = Number(tx.amount) < 0
  const confirmed = tx.links.filter((l) => l.status === 'confirmed')
  const suggested = tx.links.filter((l) => l.status === 'suggested')
  const docLink = (l: { id: string; supplier_name: string | null; date: string | null; total: string | null }) => (
    <button type="button" className="link" onClick={() => openDocument(l.id)}>
      {l.supplier_name ?? 'Justificatif'} · {formatDate(l.date)} · {formatAmount(l.total)}
    </button>
  )

  return (
    <li className={`card tx ${tx.status}`}>
      <div className="tx-head">
        <span className="tx-date">{formatDate(tx.booking_date)}</span>
        <span className="tx-desc">
          <strong>{tx.counterparty ?? tx.description.split(' · ')[0]}</strong>
          <div className="muted small">
            {account}
            {tx.card_last4 && ` · carte ···${tx.card_last4}`} · {parseBankText(tx.description).fields.length > 0 ? <BankDetail description={tx.description} /> : tx.description}
          </div>
        </span>
        <span className={`amount ${out ? 'out' : 'in'}`}>{formatAmount(tx.amount, tx.currency)}</span>
      </div>

      {tx.kind === 'card_settlement' && <p className="tx-note ok">Débit mensuel de la carte : rapproché de son relevé.</p>}
      {tx.kind === 'income' && tx.status === 'open' && (
        <p className="tx-note muted">Entrée d’argent (client, remboursement…) : pas de justificatif d’achat attendu.</p>
      )}

      {confirmed.length > 0 && tx.kind !== 'card_settlement' && (
        <div className="tx-links">
          <span className="tx-note ok">{tx.kind === 'reimbursement' ? 'Rembourse :' : 'Justificatif :'}</span>
          {confirmed.map((l) => (
            <span key={l.id} className="tx-link">
              {docLink(l)}
              <button
                type="button"
                className="link danger"
                aria-label={`Délier ${l.supplier_name ?? 'justificatif'}`}
                onClick={() => act.mutate(() => bank.unlink(tx.id, l.id))}
              >
                Délier
              </button>
            </span>
          ))}
        </div>
      )}

      {tx.status === 'open' && suggested.length > 0 && tx.kind === 'reimbursement' && (
        <div className="tx-links">
          <span className="tx-note">Remboursement de {suggested.length} note(s) de frais ?</span>
          {suggested.map((l) => (
            <span key={l.id} className="tx-link">
              {docLink(l)}
            </span>
          ))}
          <button
            type="button"
            className="small-btn"
            onClick={() =>
              act.mutate(() =>
                bank.link(
                  tx.id,
                  suggested.map((l) => l.id),
                  'reimbursement',
                ),
              )
            }
          >
            Confirmer le remboursement
          </button>
        </div>
      )}

      {tx.status === 'open' && suggested.length > 0 && tx.kind !== 'reimbursement' && (
        <div className="tx-links">
          <span className="tx-note">Correspond peut-être à :</span>
          {suggested.map((l) => (
            <span key={l.id} className="tx-link">
              {docLink(l)}
              <span className="muted small">{Math.round(l.score * 100)} %</span>
              <button type="button" className="small-btn" onClick={() => act.mutate(() => bank.link(tx.id, [l.id], 'payment'))}>
                C’est lui
              </button>
            </span>
          ))}
        </div>
      )}

      {tx.status === 'open' && out && (
        <div className="tx-actions">
          <button type="button" className="link" onClick={() => setPicking(!picking)} aria-expanded={picking}>
            Associer un justificatif…
          </button>
          <button type="button" className="link" onClick={() => act.mutate(() => bank.ignore(tx.id, true))}>
            Pas de justificatif (frais, taxe…)
          </button>
        </div>
      )}
      {tx.status === 'ignored' && (
        <div className="tx-actions">
          <button type="button" className="link" onClick={() => act.mutate(() => bank.ignore(tx.id, false))}>
            Remettre à traiter
          </button>
        </div>
      )}
      {picking && (
        <DocPicker
          tx={tx}
          documents={documents}
          onPick={(ids, kind) => {
            setPicking(false)
            act.mutate(() => bank.link(tx.id, ids, kind))
          }}
        />
      )}
      {act.error && (
        <p className="error" role="alert">
          {act.error.message}
        </p>
      )}
    </li>
  )
}

/** Choose the document(s) a movement pays: same amount first, then by date. */
function DocPicker({
  tx,
  documents,
  onPick,
}: {
  tx: Transaction
  documents: DocumentSummary[]
  onPick: (ids: string[], kind: 'payment' | 'reimbursement') => void
}) {
  const [q, setQ] = useState('')
  const amount = Math.abs(Number(tx.amount))
  const day = new Date(tx.booking_date).getTime()
  const norm = (s: string) =>
    s
      .normalize('NFD')
      .replace(/\p{Diacritic}/gu, '')
      .toLowerCase()
  const list = documents
    .filter((d) => d.total && !d.paid_on && d.status !== 'failed' && !ARCHIVE_TYPES.has(d.doc_type ?? ''))
    .filter((d) => !q || norm(`${d.supplier_name ?? ''} ${d.total}`).includes(norm(q)))
    .map((d) => ({
      d,
      gap: Math.abs(Number(d.total) - amount),
      days: d.date ? Math.abs(new Date(d.date).getTime() - day) / 864e5 : 999,
    }))
    .sort((a, b) => (a.gap < 0.005 ? 0 : 1) - (b.gap < 0.005 ? 0 : 1) || a.days - b.days)
    .slice(0, 15)
  return (
    <div className="doc-picker">
      <input
        aria-label="Chercher un justificatif"
        placeholder="Fournisseur ou montant"
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
      <ul>
        {list.map(({ d, gap }) => (
          <li key={d.id}>
            <button
              type="button"
              className="link"
              onClick={() => onPick([d.id], d.paid_by === 'personal' ? 'reimbursement' : 'payment')}
            >
              {d.supplier_name ?? d.original_filename ?? 'Justificatif'}
            </button>{' '}
            <span className={gap < 0.005 ? 'ok small' : 'muted small'}>
              {formatDate(d.date)} · {formatAmount(d.total, d.currency)}
              {d.paid_by === 'personal' && ' · note de frais'}
            </span>
          </li>
        ))}
        {list.length === 0 && <li className="muted">Aucun justificatif.</li>}
      </ul>
    </div>
  )
}

function Accounts({ accounts, onChange }: { accounts: Account[]; onChange: () => void }) {
  const [editing, setEditing] = useState<string | null>(null) // account id, or "new"
  return (
    <section className="card group accounts">
      <div className="group-head">
        <h3>Comptes et cartes</h3>
        {editing !== 'new' && (
          <button type="button" className="secondary small-btn" onClick={() => setEditing('new')}>
            Ajouter
          </button>
        )}
      </div>
      <p className="muted small">
        Pour les cartes, seuls les 4 derniers chiffres sont enregistrés : jamais le numéro complet, la date
        d’expiration ni le code.
      </p>
      <ul className="account-list">
        {accounts.map((a) =>
          editing === a.id ? (
            <li key={a.id}>
              <AccountForm
                account={a}
                accounts={accounts}
                onDone={() => {
                  setEditing(null)
                  onChange()
                }}
              />
            </li>
          ) : (
            <li key={a.id} className="account">
              <span>
                <strong>{a.name}</strong>
                <span className="muted small">
                  {a.kind === 'bank' ? `Compte · ${a.iban ?? 'IBAN non renseigné'}` : `Carte de crédit ···${a.last4 ?? '????'}`}
                  {a.kind === 'credit_card' &&
                    ` · débitée sur ${accounts.find((x) => x.id === a.settles_to)?.name ?? 'compte non précisé'}`}
                  {` · ${a.transaction_count} mouvement${a.transaction_count > 1 ? 's' : ''}`}
                  {a.last_movement && `, jusqu’au ${formatDate(a.last_movement)}`}
                </span>
              </span>
              <button type="button" className="link" onClick={() => setEditing(a.id)}>
                Modifier
              </button>
            </li>
          ),
        )}
      </ul>
      {editing === 'new' && (
        <AccountForm
          accounts={accounts}
          onDone={() => {
            setEditing(null)
            onChange()
          }}
        />
      )}
    </section>
  )
}

function AccountForm({ account, accounts, onDone }: { account?: Account; accounts: Account[]; onDone: () => void }) {
  const [form, setForm] = useState<AccountIn>({
    name: account?.name ?? '',
    kind: account?.kind ?? 'bank',
    iban: account?.iban ?? '',
    last4: account?.last4 ?? '',
    settles_to: account?.settles_to ?? null,
  })
  const save = useMutation({
    mutationFn: () => {
      const body: AccountIn = {
        ...form,
        iban: form.kind === 'bank' ? form.iban || null : null,
        last4: form.kind === 'credit_card' ? form.last4 || null : null,
        settles_to: form.kind === 'credit_card' ? form.settles_to : null,
      }
      return account ? bank.updateAccount(account.id, body) : bank.createAccount(body)
    },
    onSuccess: onDone,
  })
  const remove = useMutation({ mutationFn: () => bank.deleteAccount(account!.id), onSuccess: onDone })
  const set = (patch: Partial<AccountIn>) => setForm({ ...form, ...patch })
  const banks = accounts.filter((a) => a.kind === 'bank' && a.id !== account?.id)
  return (
    <form
      className="account-form"
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate()
      }}
    >
      <div className="field-grid">
        <div className="field">
          <label htmlFor="acc-name">Nom</label>
          <input id="acc-name" required value={form.name} onChange={(e) => set({ name: e.target.value })} placeholder="BIL pro" />
        </div>
        <div className="field">
          <label htmlFor="acc-kind">Type</label>
          <select id="acc-kind" value={form.kind} onChange={(e) => set({ kind: e.target.value as AccountIn['kind'] })}>
            <option value="bank">Compte bancaire</option>
            <option value="credit_card">Carte de crédit</option>
          </select>
        </div>
        {form.kind === 'bank' ? (
          <div className="field">
            <label htmlFor="acc-iban">IBAN</label>
            <input id="acc-iban" value={form.iban ?? ''} onChange={(e) => set({ iban: e.target.value })} placeholder="LU.." />
          </div>
        ) : (
          <>
            <div className="field">
              <label htmlFor="acc-last4">4 derniers chiffres</label>
              <input
                id="acc-last4"
                inputMode="numeric"
                maxLength={4}
                value={form.last4 ?? ''}
                onChange={(e) => set({ last4: e.target.value.replace(/\D/g, '') })}
              />
            </div>
            <div className="field">
              <label htmlFor="acc-settles">Débitée sur</label>
              <select
                id="acc-settles"
                value={form.settles_to ?? ''}
                onChange={(e) => set({ settles_to: e.target.value || null })}
              >
                <option value="">—</option>
                {banks.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name}
                  </option>
                ))}
              </select>
            </div>
          </>
        )}
      </div>
      {save.error && (
        <p className="error" role="alert">
          {save.error.message}
        </p>
      )}
      <div className="actions">
        <button type="submit" className="small-btn" disabled={save.isPending}>
          Enregistrer
        </button>
        <button type="button" className="secondary small-btn" onClick={onDone}>
          Annuler
        </button>
        <span className="spacer" />
        {account && (
          <button
            type="button"
            className="link danger"
            onClick={() => {
              if (window.confirm('Supprimer ce compte et ses mouvements ? Les justificatifs sont conservés.')) remove.mutate()
            }}
          >
            Supprimer
          </button>
        )}
      </div>
    </form>
  )
}

function Statements({ statements, accountName }: { statements: Statement[]; accountName: (id: string) => string }) {
  if (!statements.length) return null
  return (
    <details className="card group statements">
      <summary>
        <h3>Relevés importés ({statements.length})</h3>
      </summary>
      <ul>
        {statements.map((s) => (
          <li key={s.id}>
            <strong>{s.filename ?? 'Relevé'}</strong>{' '}
            <span className="muted small">
              {FORMATS[s.format]}
              {s.account_id && ` · ${accountName(s.account_id)}`}
              {s.period_start && ` · du ${formatDate(s.period_start)} au ${formatDate(s.period_end)}`}
              {s.status === 'done' && ` · ${s.transaction_count} nouveau(x) mouvement(s)`}
              {s.total && ` · total ${formatAmount(s.total)}`}
              {s.status === 'pending' && ' · import en cours'}
              {s.status === 'failed' && ` · échec : ${s.error ?? ''}`}
            </span>
          </li>
        ))}
      </ul>
    </details>
  )
}
