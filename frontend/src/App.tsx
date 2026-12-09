import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, type Me, api } from './api.ts'
import Bank from './Bank.tsx'
import DocumentView from './DocumentView.tsx'
import Inbox from './Inbox.tsx'
import Login from './Login.tsx'
import ProfilePage from './Profile.tsx'
import { goInbox, useRoute } from './route.ts'

export default function App() {
  const me = useQuery({ queryKey: ['me'], queryFn: api.me })

  if (me.isPending) return <p className="center muted">Chargement…</p>
  if (me.error instanceof ApiError && me.error.status === 401) return <Login />
  if (me.error) return <p className="center error">Le serveur ne répond pas. Réessaie plus tard.</p>
  return <Shell me={me.data} />
}

function Shell({ me }: { me: Me }) {
  const queryClient = useQueryClient()
  const route = useRoute()
  const logout = useMutation({
    mutationFn: api.logout,
    onSuccess: () => queryClient.clear(),
  })

  return (
    <div className="app">
      <header className="topbar">
        <a
          className="brand"
          href="#"
          onClick={(e) => {
            e.preventDefault()
            goInbox(true)
          }}
        >
          Justif
        </a>
        <nav className="nav" aria-label="Sections">
          <a href="#/" aria-current={route.name === 'inbox' || route.name === 'document' ? 'page' : undefined}>
            Justificatifs
          </a>
          <a href="#/banque" aria-current={route.name === 'bank' ? 'page' : undefined}>
            Banque
          </a>
        </nav>
        <span className="muted org">{me.organization.name}</span>
        <a className="link profile-link" href="#/profil" aria-current={route.name === 'profile' ? 'page' : undefined}>
          Mon compte
        </a>
        <button className="link" onClick={() => logout.mutate()}>
          Se déconnecter
        </button>
      </header>
      <main className={route.name === 'document' ? 'content wide' : 'content'}>
        {route.name === 'document' ? (
          <DocumentView id={route.id} />
        ) : route.name === 'bank' ? (
          <Bank />
        ) : route.name === 'profile' ? (
          <ProfilePage />
        ) : (
          <Inbox filters={route.filters} />
        )}
      </main>
    </div>
  )
}
