import type { DocumentDetail } from './api.ts'
import { formatAmount } from './route.ts'
import { LU_RATES, type SplitState, itemKey, itemsOf, rateText } from './splitState.ts'

/**
 * Mixed receipts: only part of a receipt is professional. The person ticks the
 * professional rows on the image (or types the amount); the API recomputes the
 * amounts, this module only previews them.
 */

/** Professional amount incl. VAT and VAT by rate (receipt amounts include VAT). */
function preview(doc: DocumentDetail, s: SplitState) {
  const byRate = new Map<number, number>()
  if (s.mode === 'manual') {
    const t = Number(s.total.replace(',', '.'))
    if (!Number.isNaN(t) && s.total) byRate.set(Number(s.rate), t)
  } else {
    const items = itemsOf(doc)
    for (const [k, rate] of Object.entries(s.lines)) {
      const it = items.get(k)
      if (it) byRate.set(Number(rate ?? 0), (byRate.get(Number(rate ?? 0)) ?? 0) + Number(it.amount))
    }
  }
  const cents = (n: number) => Math.round(n * 100) / 100
  const vat = [...byRate].map(([rate, gross]) => ({ rate, vat: cents((gross * rate) / (100 + rate)) }))
  const pro = cents([...byRate.values()].reduce((a, b) => a + b, 0))
  return { pro, vat }
}

export function SplitSection({
  doc,
  split,
  total,
  paidBy,
  onChange,
}: {
  doc: DocumentDetail
  split: SplitState
  total: number | null
  paidBy: string | null
  onChange: (s: SplitState) => void
}) {
  const items = itemsOf(doc)
  const rates = [...new Set([...doc.vat_lines.map((l) => rateText(l.rate)!), ...LU_RATES])]
  const { pro, vat } = preview(doc, split)
  const personal = total !== null ? Math.round((total - pro) * 100) / 100 : null
  const vatTotal = vat.reduce((t, v) => t + v.vat, 0)
  const ticked = Object.entries(split.lines)
    .map(([k, rate]) => ({ k, rate, item: items.get(k) }))
    .filter((x) => x.item)
    .sort((a, b) => a.item!.page - b.item!.page || a.item!.row - b.item!.row)
  const mode = (m: SplitState['mode']) => onChange({ ...split, mode: m })

  return (
    <section className="card group" aria-labelledby="split-title">
      <div className="group-head">
        <h3 id="split-title">Part professionnelle</h3>
        <div className="toggle" role="group" aria-label="Part professionnelle">
          <button type="button" aria-pressed={split.mode === 'all'} onClick={() => mode('all')}>
            Tout pro
          </button>
          <button type="button" aria-pressed={split.mode !== 'all'} onClick={() => mode(items.size ? 'lines' : 'manual')}>
            Mixte
          </button>
        </div>
      </div>

      {split.mode !== 'all' && (
        <>
          <div className="toggle sub" role="group" aria-label="Façon de séparer">
            <button
              type="button"
              aria-pressed={split.mode === 'lines'}
              disabled={!items.size}
              onClick={() => mode('lines')}
            >
              Cocher les lignes
            </button>
            <button type="button" aria-pressed={split.mode === 'manual'} onClick={() => mode('manual')}>
              Saisir le montant
            </button>
          </div>

          {split.mode === 'lines' && (
            <>
              <p className="muted small">Touche sur l’image les lignes professionnelles. Le reste est perso.</p>
              {ticked.length > 0 && (
                <ul className="split-lines">
                  {ticked.map(({ k, rate, item }) => (
                    <li key={k}>
                      <span className="split-text">{item!.text}</span>
                      <span className="amount">{formatAmount(item!.amount)}</span>
                      <select
                        aria-label={`Taux de TVA : ${item!.text}`}
                        value={rate ?? '0'}
                        onChange={(e) => onChange({ ...split, lines: { ...split.lines, [k]: e.target.value } })}
                      >
                        {rates.map((r) => (
                          <option key={r} value={r}>
                            {r} %
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        className="link danger"
                        aria-label={`Retirer : ${item!.text}`}
                        onClick={() => {
                          const lines = { ...split.lines }
                          delete lines[k]
                          onChange({ ...split, lines })
                        }}
                      >
                        ✕
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}

          {split.mode === 'manual' && (
            <div className="field-grid">
              <div className="field">
                <label htmlFor="split-total">Montant pro TTC</label>
                <input
                  id="split-total"
                  inputMode="decimal"
                  value={split.total}
                  onChange={(e) => onChange({ ...split, total: e.target.value })}
                />
              </div>
              <div className="field">
                <label htmlFor="split-rate">Taux de TVA</label>
                <select id="split-rate" value={split.rate} onChange={(e) => onChange({ ...split, rate: e.target.value })}>
                  {rates.map((r) => (
                    <option key={r} value={r}>
                      {r} %
                    </option>
                  ))}
                </select>
              </div>
            </div>
          )}

          <dl className="split-sum">
            <div>
              <dt>Pro</dt>
              <dd>
                {formatAmount(pro.toFixed(2))}
                {vatTotal > 0 && <span className="muted"> dont TVA {formatAmount(vatTotal.toFixed(2))}</span>}
              </dd>
            </div>
            {personal !== null && (
              <div className={personal < 0 ? 'bad' : ''}>
                <dt>Perso</dt>
                <dd>{formatAmount(personal.toFixed(2))}</dd>
              </div>
            )}
          </dl>
          {personal !== null && personal < 0 && (
            <p className="warning" role="status">
              La part pro dépasse le total du justificatif.
            </p>
          )}
        </>
      )}

      {paidBy === 'personal' && total !== null && (
        <p className="owed">
          Payé par toi : la société te doit <strong>{formatAmount((split.mode === 'all' ? total : pro).toFixed(2))}</strong>.
        </p>
      )}
      {paidBy === 'company' && split.mode !== 'all' && personal !== null && personal > 0 && (
        <p className="owed">
          Payé par la société : tu lui dois la part perso, <strong>{formatAmount(personal.toFixed(2))}</strong>.
        </p>
      )}
    </section>
  )
}

/** The receipt rows on the image, to tick as professional. */
export function ItemMarks({
  doc,
  page,
  split,
  onToggle,
}: {
  doc: DocumentDetail
  page: number
  split: SplitState
  onToggle: (key: string) => void
}) {
  const items = doc.pages.find((p) => p.index === page)?.items ?? []
  return (
    <>
      {items.map((it) => {
        const key = itemKey(page, it.row)
        const on = key in split.lines
        const [x0, y0, x1, y1] = it.box
        return (
          <button
            key={key}
            type="button"
            className={`item-mark${on ? ' on' : ''}`}
            aria-pressed={on}
            aria-label={`${on ? 'Pro' : 'Perso'} : ${it.text}`}
            onClick={() => onToggle(key)}
            style={{
              left: `${(x0 - 0.01) * 100}%`,
              top: `${(y0 - 0.004) * 100}%`,
              width: `${(x1 - x0 + 0.02) * 100}%`,
              height: `${(y1 - y0 + 0.008) * 100}%`,
            }}
          >
            <span className="item-tag">{on ? 'Pro' : 'Perso'}</span>
          </button>
        )
      })}
    </>
  )
}
