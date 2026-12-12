import { useState } from 'react'
import { parseBankText } from './bankText.ts'

/**
 * The headline of a bank movement, with a small ⓘ button that opens its details
 * (purpose, beneficiary, account, bank): readable on a phone, where hovering does nothing.
 */
export default function BankDetail({ description, className }: { description: string; className?: string }) {
  const [open, setOpen] = useState(false)
  const text = parseBankText(description)
  if (text.fields.length === 0) return <span className={className}>{description || '—'}</span>
  return (
    <div className={`bank-detail ${className ?? ''}`}>
      <div className="bank-headline-row">
        <span className="bank-headline" title={description}>
          {text.headline}
        </span>
        <button
          type="button"
          className="bank-info-btn"
          aria-label="Détails du paiement"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
        >
          ⓘ
        </button>
      </div>
      {open && (
        <dl className="bank-fields">
          {text.fields.map((f) => (
            <div key={f.label}>
              <dt>{f.label}</dt>
              <dd>{f.value}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  )
}
