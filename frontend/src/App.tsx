import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { ApiError, type Me, api } from './api.ts'
import Bank from './Bank.tsx'
import DocumentView from './DocumentView.tsx'
import Export from './Export.tsx'
import Inbox from './Inbox.tsx'
import Login from './Login.tsx'
import OdooGuide from './OdooGuide.tsx'
import ProfilePage from './Profile.tsx'
import Reconciliation from './Reconciliation.tsx'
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
  const documents = useQuery({ queryKey: ['documents'], queryFn: api.documents })
  const toReview = (documents.data ?? []).filter((d) => d.status === 'needs_review').length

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
            {toReview > 0 && (
              <span className="nav-count" aria-label={`, ${toReview} à vérifier`}>
                {toReview}
              </span>
            )}
          </a>
          <a href="#/banque" aria-current={route.name === 'bank' ? 'page' : undefined}>
            Banque
          </a>
          <a href="#/reconciliation" aria-current={route.name === 'reconciliation' ? 'page' : undefined}>
            Réconciliation
          </a>
          <a
            href="#/export"
            aria-current={route.name === 'export' || route.name === 'export-guide' ? 'page' : undefined}
          >
            Export
          </a>
        </nav>
        <AccountMenu me={me} current={route.name === 'profile'} onLogout={() => logout.mutate()} />
      </header>
      <main className={route.name === 'document' || route.name === 'reconciliation' ? 'content wide' : 'content'}>
        {route.name === 'document' ? (
          <DocumentView id={route.id} />
        ) : route.name === 'bank' ? (
          <Bank />
        ) : route.name === 'reconciliation' ? (
          <Reconciliation from={route.from} to={route.to} month={route.month} />
        ) : route.name === 'export' ? (
          <Export />
        ) : route.name === 'export-guide' ? (
          <OdooGuide />
        ) : route.name === 'profile' ? (
          <ProfilePage />
        ) : (
          <Inbox filters={route.filters} />
        )}
      </main>
    </div>
  )
}

const ROLES: Record<string, string> = { owner: 'propriétaire', admin: 'administrateur', member: 'membre' }

/** Company, account and sign-out in one menu: closes on a click outside, Escape or a choice. */
function AccountMenu({ me, current, onLogout }: { me: Me; current: boolean; onLogout: () => void }) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!open) return
    const outside = (e: PointerEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false)
    }
    const away = () => setOpen(false)
    document.addEventListener('pointerdown', outside)
    window.addEventListener('hashchange', away)
    return () => {
      document.removeEventListener('pointerdown', outside)
      window.removeEventListener('hashchange', away)
    }
  }, [open])
  const name = me.organization.name
  return (
    <div
      className="account"
      ref={box}
      onKeyDown={(e) => {
        if (e.key === 'Escape' && open) {
          setOpen(false)
          button.current?.focus()
        }
      }}
    >
      <button
        ref={button}
        type="button"
        className={current ? 'account-btn current' : 'account-btn'}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span className="account-initial" aria-hidden="true">
          {name.slice(0, 1).toUpperCase()}
        </span>
        <span className="account-name">{name}</span>
        <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
          <path d="M6 9l6 6 6-6" />
        </svg>
      </button>
      {open && (
        <div className="account-menu" role="menu" aria-label="Compte">
          <div className="account-who">
            <strong>{name}</strong>
            <span className="muted small">
              {me.email} · {ROLES[me.role] ?? me.role}
            </span>
          </div>
          <a role="menuitem" href="#/profil" onClick={() => setOpen(false)}>
            Mon compte
          </a>
          <button role="menuitem" type="button" className="danger" onClick={onLogout}>
            Se déconnecter
          </button>
        </div>
      )}
    </div>
  )
}
