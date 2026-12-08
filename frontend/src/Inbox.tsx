import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { type DocumentSummary, api, pageUrl } from './api.ts'
import { PROCESSING, STATUS_LABELS, formatAmount, formatDate, go } from './route.ts'

export default function Inbox() {
  const queryClient = useQueryClient()
  const documents = useQuery({
    queryKey: ['documents'],
    queryFn: api.documents,
    // Poll while the worker reads new documents.
    refetchInterval: (q) => (q.state.data?.some((d) => PROCESSING.has(d.status)) ? 1500 : false),
  })
  const [notice, setNotice] = useState<string | null>(null)
  const upload = useMutation({
    mutationFn: api.upload,
    onSuccess: (results) => {
      const dup = results.filter((r) => r.duplicate).length
      setNotice(dup ? `${dup} fichier(s) déjà présent(s), ignoré(s).` : null)
      void queryClient.invalidateQueries({ queryKey: ['documents'] })
    },
  })

  return (
    <>
      <UploadBar onFiles={(files) => upload.mutate(files)} busy={upload.isPending} />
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

      <h2>Boîte de réception</h2>
      {documents.isPending && <p className="muted">Chargement…</p>}
      {documents.error && <p className="error">{documents.error.message}</p>}
      {documents.data?.length === 0 && (
        <div className="empty card">
          <p>Aucun justificatif pour l’instant.</p>
          <p className="muted">Prends un ticket en photo ou ajoute des fichiers ci-dessus.</p>
        </div>
      )}
      {documents.data && documents.data.length > 0 && (
        <ul className="doc-list">
          {documents.data.map((d) => (
            <DocumentRow key={d.id} doc={d} />
          ))}
        </ul>
      )}
    </>
  )
}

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
      <span className="muted hint">ou glisse tes photos ici (JPEG, PNG, HEIC)</span>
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
        accept="image/*,.heic,.heif"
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

function DocumentRow({ doc }: { doc: DocumentSummary }) {
  const busy = PROCESSING.has(doc.status)
  const total = formatAmount(doc.total, doc.currency)
  return (
    <li>
      <a
        className="card doc"
        href={`#/doc/${doc.id}`}
        onClick={(e) => {
          e.preventDefault()
          go({ name: 'document', id: doc.id })
        }}
      >
        {doc.has_thumbnail ? (
          <img className="thumb" src={pageUrl(doc.id, 'thumb')} alt="" loading="lazy" />
        ) : (
          <span className={`thumb placeholder${busy ? ' busy' : ''}`} aria-hidden />
        )}
        <span className="doc-main">
          <strong>{doc.supplier_name ?? doc.original_filename ?? 'Sans nom'}</strong>
          <span className="muted">
            {formatDate(doc.date) ?? 'Date ?'}
            {doc.status === 'needs_review' && doc.to_check > 0 && ` · ${doc.to_check} champ(s) à vérifier`}
          </span>
        </span>
        {total && <span className="amount">{total}</span>}
        <span className={`badge ${doc.status}`}>{STATUS_LABELS[doc.status] ?? doc.status}</span>
      </a>
    </li>
  )
}
