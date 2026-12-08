import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type Me, api } from './api.ts'

const STATUS_LABELS: Record<string, string> = {
  uploaded: 'Reçu',
  processing: 'En cours',
  needs_review: 'À vérifier',
  validated: 'Validé',
  exported: 'Exporté',
  failed: 'Échec',
  duplicate: 'Doublon',
}

export default function Inbox({ me }: { me: Me }) {
  const queryClient = useQueryClient()
  const documents = useQuery({ queryKey: ['documents'], queryFn: api.documents })
  const logout = useMutation({
    mutationFn: api.logout,
    onSuccess: () => queryClient.clear(),
  })

  return (
    <div className="app">
      <header className="topbar">
        <span className="brand">Justif</span>
        <span className="muted org">{me.organization.name}</span>
        <button className="link" onClick={() => logout.mutate()}>
          Se déconnecter
        </button>
      </header>
      <main className="content">
        <h2>Boîte de réception</h2>
        {documents.isPending && <p className="muted">Chargement…</p>}
        {documents.error && <p className="error">{documents.error.message}</p>}
        {documents.data?.length === 0 && (
          <div className="empty card">
            <p>Aucun justificatif pour l’instant.</p>
            <p className="muted">L’ajout de photos et de fichiers arrive à la prochaine étape.</p>
          </div>
        )}
        {documents.data && documents.data.length > 0 && (
          <ul className="doc-list">
            {documents.data.map((d) => (
              <li key={d.id} className="card doc">
                <span>{d.original_filename ?? 'Sans nom'}</span>
                <span className={`badge ${d.status}`}>{STATUS_LABELS[d.status] ?? d.status}</span>
                <time className="muted" dateTime={d.created_at}>
                  {new Date(d.created_at).toLocaleDateString('fr-LU')}
                </time>
              </li>
            ))}
          </ul>
        )}
      </main>
    </div>
  )
}
