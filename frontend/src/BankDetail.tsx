import { useRef } from 'react'
import { parseBankText } from './bankText.ts'

/**
 * The headline of a bank movement, with a small ⓘ button that opens its details in a
 * dialog (purpose, beneficiary, account, bank). The dialog is drawn above the page, so the
 * narrow, clipped cells of the reconciliation do not cut it off.
 */
export default function BankDetail({ description, className }: { description: string; className?: string }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const text = parseBankText(description)
  if (text.fields.length === 0) return <span className={className}>{description || '—'}</span>
  return (
    <span className={`bank-detail ${className ?? ''}`}>
      <span className="bank-headline" title={description}>
        {text.headline}
      </span>
      <button
        type="button"
        className="bank-info-btn"
        aria-label="Détails du paiement"
        onClick={(e) => {
          e.stopPropagation()
          dialog.current?.showModal()
        }}
      >
        ⓘ
      </button>
      <dialog ref={dialog} className="bank-dialog" aria-label="Détails du paiement" onClick={(e) => e.stopPropagation()}>
        <h3>Détails du paiement</h3>
        <dl className="bank-fields">
          {text.fields.map((f) => (
            <div key={f.label}>
              <dt>{f.label}</dt>
              <dd>{f.value}</dd>
            </div>
          ))}
        </dl>
        <form method="dialog">
          <button type="submit" className="secondary">
            Fermer
          </button>
        </form>
      </dialog>
    </span>
  )
}
