import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import App from './App.tsx'

const ME = { email: 'moi@example.com', role: 'owner', organization: { id: '1', name: 'Lalulu', country: 'LU' } }

function json(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))
}

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  )
}

describe('App', () => {
  it('shows the login form when not signed in', async () => {
    vi.stubGlobal('fetch', vi.fn(() => json(401, { detail: 'Non connecté' })))
    renderApp()
    expect(await screen.findByRole('button', { name: 'Se connecter' })).toBeInTheDocument()
  })

  it('shows the server error message on a wrong password', async () => {
    const fetchMock = vi.fn((url: string) =>
      url.endsWith('/auth/login')
        ? json(401, { detail: 'E-mail ou mot de passe incorrect' })
        : json(401, { detail: 'Non connecté' }),
    )
    vi.stubGlobal('fetch', fetchMock)
    renderApp()
    await userEvent.type(await screen.findByLabelText('E-mail'), 'moi@example.com')
    await userEvent.type(screen.getByLabelText('Mot de passe'), 'faux')
    await userEvent.click(screen.getByRole('button', { name: 'Se connecter' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('E-mail ou mot de passe incorrect')
  })

  it('logs in and shows the empty inbox', async () => {
    let signedIn = false
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.endsWith('/auth/login')) {
          signedIn = true
          return json(200, ME)
        }
        if (url.endsWith('/documents')) return json(200, [])
        return signedIn ? json(200, ME) : json(401, { detail: 'Non connecté' })
      }),
    )
    renderApp()
    await userEvent.type(await screen.findByLabelText('E-mail'), 'moi@example.com')
    await userEvent.type(screen.getByLabelText('Mot de passe'), 'un-mot-de-passe-solide')
    await userEvent.click(screen.getByRole('button', { name: 'Se connecter' }))
    expect(await screen.findByText('Boîte de réception')).toBeInTheDocument()
    expect(await screen.findByText('Aucun justificatif pour l’instant.')).toBeInTheDocument()
    expect(screen.getByText('Lalulu')).toBeInTheDocument()
  })
})
