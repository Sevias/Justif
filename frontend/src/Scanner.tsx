import { type Ref, useImperativeHandle, useRef, useState } from 'react'
import { pageUrl } from './api.ts'

export interface ScannerHandle {
  /**
   * Starts a scan and opens the camera at once. Call it inside the tap that opens the
   * scan screen: a browser only opens the camera on a direct tap, not after a render.
   */
  start: () => void
}

interface Ticket {
  id: string
  pages: number
}

/**
 * Scan mode: stays open while tickets are photographed one after the other. Each photo
 * is a new ticket, unless "page suivante" is chosen: then the next photo becomes another
 * page (or the verso) of that same ticket. Leaves only with the "Terminer" button.
 * Always mounted, so the camera input exists when the scan button is tapped.
 */
export default function Scanner({
  ref,
  open,
  single = false,
  title,
  onNew,
  onAddFace,
  onDone,
}: {
  ref?: Ref<ScannerHandle>
  open: boolean
  /** One document only (the receipt of one movement): pages can be added, not tickets. */
  single?: boolean
  title?: string
  onNew: (file: File) => Promise<string>
  onAddFace: (id: string, file: File) => Promise<void>
  onDone: () => void
}) {
  const camera = useRef<HTMLInputElement>(null)
  const [tickets, setTickets] = useState<Ticket[]>([])
  // Ticket that the next photo adds a page to; null = a new ticket.
  const [target, setTarget] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const shoot = (next: string | null) => {
    setTarget(next)
    camera.current?.click()
  }

  useImperativeHandle(ref, () => ({
    start: () => {
      setTickets([])
      setError(null)
      shoot(null)
    },
  }))

  const capture = async (file: File) => {
    setBusy(true)
    setError(null)
    try {
      if (target) {
        await onAddFace(target, file)
        setTickets((list) => list.map((t) => (t.id === target ? { ...t, pages: t.pages + 1 } : t)))
      } else {
        const id = await onNew(file)
        setTickets((list) => [...list, { id, pages: 1 }])
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Envoi impossible, réessaie.')
    } finally {
      setTarget(null)
      setBusy(false)
    }
  }

  const input = (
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
  )
  const last = tickets.at(-1)
  const numberOf = (id: string) => tickets.findIndex((t) => t.id === id) + 1
  const panel = (
    <div className="scanner card" data-testid="scanner">
      <div className="scanner-head">
        <strong>{title ?? `Scan · ${tickets.length} ticket${tickets.length > 1 ? 's' : ''}`}</strong>
        <button type="button" className="secondary" onClick={onDone} disabled={busy}>
          Terminer
        </button>
      </div>

      <div className="scanner-actions">
        {!(single && last) && (
          <button type="button" disabled={busy} onClick={() => shoot(null)}>
            {busy ? 'Envoi…' : tickets.length === 0 ? 'Prendre une photo' : 'Ticket suivant'}
          </button>
        )}
        {last && (
          <button type="button" className="secondary" disabled={busy} onClick={() => shoot(last.id)}>
            Page suivante du ticket {tickets.length}
          </button>
        )}
      </div>
      {last && !single && (
        <p className="muted small">
          « Ticket suivant » = un autre document. « Page suivante » = même document (verso, page 2…).
        </p>
      )}
      {target && (
        <p className="muted" role="status">
          Prochaine photo : page suivante du ticket {numberOf(target)}.{' '}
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
          {tickets.map((t, i) => (
            <li key={t.id}>
              <img src={pageUrl(t.id, 'thumb')} alt={`Ticket ${i + 1}`} className="thumb" />
              <span>
                Ticket {i + 1}
                <span className="muted small">
                  {' '}
                  · {t.pages} page{t.pages > 1 ? 's' : ''}
                </span>
              </span>
              <button type="button" className="link" disabled={busy} onClick={() => shoot(t.id)}>
                + page
              </button>
            </li>
          ))}
        </ol>
      )}
    </div>
  )

  // The camera input stays at the same place whether the panel is open or not: it is
  // opened by the tap that opens the panel, and must not be recreated by it.
  return (
    <>
      {open && panel}
      {input}
    </>
  )
}
