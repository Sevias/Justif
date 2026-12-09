import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App.tsx'

const ME = { email: 'moi@example.com', role: 'owner', organization: { id: '1', name: 'Lalulu', country: 'LU' } }
const PROFILE = {
  email: 'moi@example.com',
  role: 'owner',
  created_at: '2026-11-02T10:00:00Z',
  other_sessions: 2,
  organization_name: 'Lalulu',
  organization_vat: null,
  country: 'LU',
  members: [{ email: 'moi@example.com', role: 'owner' }],
}

function json(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))
}

afterEach(() => {
  window.location.hash = ''
})

describe('profile', () => {
  it('changes the password', async () => {
    window.location.hash = '#/profil'
    let wrong = true
    const fetchMock = vi.fn((url: string, _init?: RequestInit) => {
      if (url.endsWith('/auth/me')) return json(200, ME)
      if (url.endsWith('/auth/profile')) return json(200, PROFILE)
      if (url.endsWith('/mail/info')) return json(200, { enabled: false, address: null, senders: [] })
      if (url.endsWith('/auth/password')) {
        if (wrong) {
          wrong = false
          return json(400, { detail: 'Mot de passe actuel incorrect' })
        }
        return json(200, { ...PROFILE, other_sessions: 0 })
      }
      return json(404, {})
    })
    vi.stubGlobal('fetch', fetchMock)
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <App />
      </QueryClientProvider>,
    )

    expect(await screen.findByText(/sur 2 autres navigateurs/)).toBeInTheDocument()
    const submit = screen.getByRole('button', { name: 'Changer le mot de passe' })
    await userEvent.type(screen.getByLabelText('Mot de passe actuel'), 'ancien')
    await userEvent.type(screen.getByLabelText('Nouveau mot de passe'), 'court')
    expect(submit).toBeDisabled()
    await userEvent.type(screen.getByLabelText('Nouveau mot de passe'), '-mais-plus-long')
    await userEvent.type(screen.getByLabelText('Confirmer le nouveau mot de passe'), 'autre')
    expect(screen.getByText('Les deux mots de passe ne correspondent pas.')).toBeInTheDocument()
    await userEvent.clear(screen.getByLabelText('Confirmer le nouveau mot de passe'))
    await userEvent.type(screen.getByLabelText('Confirmer le nouveau mot de passe'), 'court-mais-plus-long')
    await userEvent.click(submit)
    expect(await screen.findByText('Mot de passe actuel incorrect')).toBeInTheDocument()
    await userEvent.click(submit)
    expect(await screen.findByText(/Mot de passe changé/)).toBeInTheDocument()
    expect(screen.getByText('Tu n’es connecté que sur cet appareil.')).toBeInTheDocument()
    const call = fetchMock.mock.calls.findLast(([u]) => String(u).endsWith('/auth/password'))!
    expect(JSON.parse(call[1]!.body as string)).toEqual({ current_password: 'ancien', new_password: 'court-mais-plus-long' })
  })
})
