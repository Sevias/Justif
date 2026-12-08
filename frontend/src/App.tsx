import { useQuery } from '@tanstack/react-query'
import { ApiError, api } from './api.ts'
import Inbox from './Inbox.tsx'
import Login from './Login.tsx'

export default function App() {
  const me = useQuery({ queryKey: ['me'], queryFn: api.me })

  if (me.isPending) return <p className="center muted">Chargement…</p>
  if (me.error instanceof ApiError && me.error.status === 401) return <Login />
  if (me.error) return <p className="center error">Le serveur ne répond pas. Réessaie plus tard.</p>
  return <Inbox me={me.data} />
}
