import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  type ExportAnomaly,
  type ExportBatch,
  type ExportDoc,
  type ExportPreview,
  type ExportRange,
  type ExportSettings,
  type ExportTotals,
  accountingExport,
} from './api.ts'
import { type Mode, pad, periodRange } from './exportPeriod.ts'
import { formatAmount, formatDate, openDocument } from './route.ts'

const MODES: { key: Mode; label: string }[] = [
  { key: 'month', label: 'Mois' },
  { key: 'quarter', label: 'Trimestre' },
  { key: 'year', label: 'Année' },
  { key: 'custom', label: 'Dates libres' },
]

export default function Export() {
  const qc = useQueryClient()
  const [mode, setMode] = useState<Mode>('month')
  const [values, setValues] = useState(() => {
    const now = new Date()
    return {
      month: `${now.getFullYear()}-${pad(now.getMonth() + 1)}`,
      year: String(now.getFullYear()),
      quarter: String(Math.floor(now.getMonth() / 3) + 1),
      from: '',
      to: '',
    }
  })
  const [includeExported, setIncludeExported] = useState(false)
  const set = (k: keyof typeof values) => (e: { target: { value: string } }) =>
    setValues((v) => ({ ...v, [k]: e.target.value }))

  const period = periodRange(mode, values)
  const range: ExportRange | null = period && { ...period, includeExported }

  const settings = useQuery({ queryKey: ['export-settings'], queryFn: accountingExport.settings })
  const preview = useQuery({
    queryKey: ['export-preview', range],
    queryFn: () => accountingExport.preview(range as ExportRange),
    enabled: range !== null,
  })
  const history = useQuery({ queryKey: ['export-history'], queryFn: accountingExport.history })

  // Edits live apart from the saved settings: until something is typed, the saved ones show.
  const [edits, setDraft] = useState<ExportSettings | null>(null)
  const draft = edits ?? (settings.data ? pick(settings.data) : null)
  const dirty = edits !== null && settings.data !== undefined && JSON.stringify(edits) !== JSON.stringify(pick(settings.data))

  const save = useMutation({
    mutationFn: (s: ExportSettings) => accountingExport.saveSettings(s),
    onSuccess: (data) => {
      qc.setQueryData(['export-settings'], data)
      setDraft(null)
      void qc.invalidateQueries({ queryKey: ['export-preview'] })
    },
  })

  const [notice, setNotice] = useState<string | null>(null)
  const run = useMutation({
    mutationFn: async () => {
      if (dirty && draft) await save.mutateAsync(draft)
      return accountingExport.download(range as ExportRange)
    },
    onSuccess: ({ blob, filename, missing }) => {
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      a.click()
      URL.revokeObjectURL(url)
      setNotice(
        missing > 0
          ? `Export téléchargé, mais ${missing} fichier(s) n’ont pas pu être ajoutés au ZIP.`
          : 'Export téléchargé.',
      )
      void qc.invalidateQueries({ queryKey: ['export-preview'] })
      void qc.invalidateQueries({ queryKey: ['export-history'] })
    },
    onError: () => setNotice(null),
  })

  const data = preview.data
  return (
    <>
      <div className="inbox-head">
        <h2>Export Odoo</h2>
        <a href="#/export/aide">Procédure d’import dans Odoo</a>
      </div>
      {settings.data && !settings.data.columns_verified && (
        <p className="card muted small" role="note">
          Les noms de colonnes Odoo sont <strong>provisoires</strong> : ils n’ont pas encore été vérifiés sur une
          exportation de ta base. Teste l’import avec quelques factures avant de tout importer.
        </p>
      )}

      <section className="card group">
        <h3>Période (date de la facture)</h3>
        <div className="toggle" role="group" aria-label="Type de période">
          {MODES.map((m) => (
            <button key={m.key} type="button" aria-pressed={mode === m.key} onClick={() => setMode(m.key)}>
              {m.label}
            </button>
          ))}
        </div>
        <div className="field-grid">
          {mode === 'month' && (
            <label className="field">
              Mois
              <input type="month" value={values.month} onChange={set('month')} />
            </label>
          )}
          {(mode === 'quarter' || mode === 'year') && (
            <label className="field">
              Année
              <input type="number" value={values.year} onChange={set('year')} min={2000} max={2100} />
            </label>
          )}
          {mode === 'quarter' && (
            <label className="field">
              Trimestre
              <select value={values.quarter} onChange={set('quarter')}>
                {[1, 2, 3, 4].map((q) => (
                  <option key={q} value={q}>
                    T{q}
                  </option>
                ))}
              </select>
            </label>
          )}
          {mode === 'custom' && (
            <>
              <label className="field">
                Du
                <input type="date" value={values.from} onChange={set('from')} />
              </label>
              <label className="field">
                Au
                <input type="date" value={values.to} onChange={set('to')} />
              </label>
            </>
          )}
        </div>
        <label>
          <input type="checkbox" checked={includeExported} onChange={(e) => setIncludeExported(e.target.checked)} /> Inclure
          les documents déjà exportés
        </label>
        <p className="muted small">Seuls les documents validés sont exportés.</p>
      </section>

      {draft && settings.data && (
        <Mapping
          settings={settings.data}
          draft={draft}
          onChange={setDraft}
          dirty={dirty}
          saving={save.isPending}
          onSave={() => save.mutate(draft)}
        />
      )}
      {save.error && (
        <p className="error" role="alert">
          {save.error.message}
        </p>
      )}

      <section className="card group">
        <h3>Aperçu</h3>
        {range === null && <p className="muted">Choisis une période.</p>}
        {preview.isPending && range !== null && <p className="muted">Calcul…</p>}
        {preview.error && (
          <p className="error" role="alert">
            {preview.error.message}
          </p>
        )}
        {data && <PreviewBlock data={data} />}
        <div className="actions">
          <button
            type="button"
            className="primary"
            disabled={!data || data.count === 0 || run.isPending}
            onClick={() => run.mutate()}
          >
            {run.isPending ? 'Préparation…' : 'Exporter (ZIP)'}
          </button>
        </div>
        {run.error && (
          <p className="error" role="alert">
            {run.error.message}
          </p>
        )}
        {notice && <p role="status">{notice}</p>}
      </section>

      <History batches={history.data ?? []} />
    </>
  )
}

const pick = ({ account_map, tax_map, journal }: ExportSettings) => ({ account_map, tax_map, journal })

function Mapping({
  settings,
  draft,
  onChange,
  dirty,
  saving,
  onSave,
}: {
  settings: { categories: { key: string; label: string; hint: string }[]; rates: string[] }
  draft: ExportSettings
  onChange: (s: ExportSettings) => void
  dirty: boolean
  saving: boolean
  onSave: () => void
}) {
  const map = (field: 'account_map' | 'tax_map', key: string, value: string) =>
    onChange({ ...draft, [field]: { ...draft[field], [key]: value } })
  return (
    <details className="card group">
      <summary>
        <h3 style={{ display: 'inline' }}>Correspondances Odoo</h3>
      </summary>
      <p className="muted small">
        Recopie exactement les noms qui existent dans ton Odoo (plan comptable, taxes, journal). Une case vide reste
        vide dans le fichier : rien n’est deviné.
      </p>
      <label className="field">
        Journal des achats
        <input value={draft.journal} onChange={(e) => onChange({ ...draft, journal: e.target.value })} />
      </label>
      <h4>Catégorie → compte</h4>
      <table className="map-table">
        <tbody>
          {settings.categories.map((c) => (
            <tr key={c.key}>
              <th scope="row">{c.label}</th>
              <td>
                <input
                  aria-label={`Compte pour ${c.label}`}
                  value={draft.account_map[c.key] ?? ''}
                  placeholder={c.hint}
                  onChange={(e) => map('account_map', c.key, e.target.value)}
                />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <h4>Taux de TVA → taxe Odoo</h4>
      <table className="map-table">
        <tbody>
          {settings.rates.map((r) => (
            <tr key={r}>
              <th scope="row">{Number(r)} %</th>
              <td>
                <input
                  aria-label={`Taxe pour ${Number(r)} %`}
                  value={draft.tax_map[r] ?? ''}
                  placeholder="Nom exact de la taxe dans Odoo"
                  onChange={(e) => map('tax_map', r, e.target.value)}
                />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="actions">
        <button type="button" disabled={!dirty || saving} onClick={onSave}>
          {saving ? 'Enregistrement…' : 'Enregistrer les correspondances'}
        </button>
      </div>
    </details>
  )
}

const SEVERITY: Record<ExportAnomaly['severity'], string> = {
  error: 'Erreurs (documents exclus)',
  warning: 'À vérifier',
  info: 'Informations',
}

function TotalsLine({ currency, t }: { currency: string; t: ExportTotals }) {
  return (
    <li>
      {currency} : HT {formatAmount(t.ht, currency)} · TVA {formatAmount(t.vat, currency)} · TTC{' '}
      {formatAmount(t.ttc, currency)}
      {Number(t.sans_detail_tva) !== 0 && (
        <span className="muted small"> (dont {formatAmount(t.sans_detail_tva, currency)} sans détail de TVA)</span>
      )}
    </li>
  )
}

function PreviewBlock({ data }: { data: ExportPreview }) {
  const groups = (['error', 'warning', 'info'] as const).map((sev) => {
    const byMessage = new Map<string, ExportDoc[]>()
    for (const d of data.documents)
      for (const a of d.anomalies)
        if (a.severity === sev) byMessage.set(a.message, [...(byMessage.get(a.message) ?? []), d])
    return { sev, entries: [...byMessage.entries()] }
  })
  return (
    <>
      <p role="status">
        <strong>{data.count}</strong> document{data.count > 1 ? 's' : ''} à exporter
        {data.excluded > 0 && <> · {data.excluded} exclu{data.excluded > 1 ? 's' : ''}</>}
      </p>
      {Object.keys(data.totals).length > 0 && (
        <ul>
          {Object.entries(data.totals).map(([cur, t]) => (
            <TotalsLine key={cur} currency={cur} t={t} />
          ))}
        </ul>
      )}
      {groups
        .filter((g) => g.entries.length > 0)
        .map((g) => (
          <details key={g.sev} open={g.sev !== 'info'} className="anomalies">
            <summary>
              {SEVERITY[g.sev]} ({data.anomalies[g.sev]})
            </summary>
            {g.entries.map(([message, docs]) => (
              <div key={message}>
                <p>
                  <strong>{message}</strong> ({docs.length})
                </p>
                <ul>
                  {docs.slice(0, 50).map((d) => (
                    <li key={d.id}>
                      <button type="button" className="link" onClick={() => openDocument(d.id)}>
                        {[formatDate(d.date), d.supplier || 'Fournisseur inconnu', d.number].filter(Boolean).join(' · ')}
                      </button>{' '}
                      <span className="muted small">{d.total ? formatAmount(d.total, d.currency || 'EUR') : ''}</span>
                    </li>
                  ))}
                  {docs.length > 50 && <li className="muted">… et {docs.length - 50} autres</li>}
                </ul>
              </div>
            ))}
          </details>
        ))}
    </>
  )
}

function History({ batches }: { batches: ExportBatch[] }) {
  if (batches.length === 0) return null
  return (
    <section className="card group">
      <h3>Historique des exports</h3>
      <ul>
        {batches.map((b) => (
          <li key={b.id}>
            {new Date(b.created_at).toLocaleString('fr-LU')} — {formatDate(b.period_start)} au {formatDate(b.period_end)}
            , {b.document_count} document{b.document_count > 1 ? 's' : ''}
            {b.include_exported && <span className="muted small"> (avec déjà exportés)</span>}
          </li>
        ))}
      </ul>
    </section>
  )
}
