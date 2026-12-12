import { useRef, useState } from 'react'
import { pageUrl } from './api.ts'

/**
 * Scan mode: stays open while tickets are photographed one after the other. Each
 * photo is a new document, unless "verso" is chosen: then the next photo becomes the
 * other side of that ticket. Leaves only with the "Terminer" button.
 */
export default function Scanner({
  onNew,
  onAddFace,
  onDone,
}: {
  onNew: (file: File) => Promise<string>
  onAddFace: (id: string, file: File) => Promise<void>
  onDone: () => void
}) {
  const camera = useRef<HTMLInputElement>(null)
  const [tickets, setTickets] = useState<string[]>([])
  // Document that the next photo is the other side of; null = a new ticket.
  const [target, setTarget] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const shoot = (next: string | null) => {
    setTarget(next)
    camera.current?.click()
  }

  const capture = async (file: File) => {
    setBusy(true)
    setError(null)
    try {
      if (target) {
        await onAddFace(target, file)
      } else {
        const id = await onNew(file)
        setTickets((list) => [...list, id])
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Envoi impossible, réessaie.')
    } finally {
      setTarget(null)
      setBusy(false)
    }
  }

  const last = tickets.at(-1)
  return (
    <div className="scanner card" data-testid="scanner">
      <div className="scanner-head">
        <strong>
          Scan · {tickets.length} ticket{tickets.length > 1 ? 's' : ''}
        </strong>
        <button type="button" className="secondary" onClick={onDone} disabled={busy}>
          Terminer
        </button>
      </div>

      <div className="scanner-actions">
        <button type="button" disabled={busy} onClick={() => shoot(null)}>
          {busy ? 'Envoi…' : 'Ticket suivant'}
        </button>
        {last && (
          <button type="button" className="secondary" disabled={busy} onClick={() => shoot(last)}>
            Verso du dernier
          </button>
        )}
      </div>
      {target && (
        <p className="muted" role="status">
          Prochaine photo : verso du ticket {tickets.indexOf(target) + 1}.{' '}
          <button type="button" className="link" onClick={() => setTarget(null)}>
            Annuler
          </button>
        </p>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      {tickets.length > 0 && (
        <ol className="scan-list">
          {tickets.map((id, i) => (
            <li key={id}>
              <img src={pageUrl(id, 'thumb')} alt={`Ticket ${i + 1}`} className="thumb" />
              <span>Ticket {i + 1}</span>
              <button type="button" className="link" disabled={busy} onClick={() => shoot(id)}>
                + verso
              </button>
            </li>
          ))}
        </ol>
      )}

      <input
        ref={camera}
        type="file"
        accept="image/*"
        capture="environment"
        hidden
        data-testid="camera-input"
        onChange={(e) => {
          const file = e.target.files?.[0]
          e.target.value = ''
          if (file) void capture(file)
        }}
      />
    </div>
  )
}
