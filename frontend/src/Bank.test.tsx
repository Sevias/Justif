import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App.tsx'
import type { Account, Transaction } from './api.ts'

const ME = { email: 'moi@example.com', role: 'owner', organization: { id: '1', name: 'Lalulu', country: 'LU' } }

const ACCOUNTS: Account[] = [
  { id: 'a1', name: 'BIL pro', kind: 'bank', iban: 'LU280019400644750000', last4: null, settles_to: null, transaction_count: 3, last_movement: '2026-12-06' },
  { id: 'a2', name: 'Visa ···4810', kind: 'credit_card', iban: null, last4: '4810', settles_to: 'a1', transaction_count: 1, last_movement: '2026-11-03' },
]

const doc = (id: string, supplier: string, total: string) => ({ id, status: 'suggested' as const, score: 0.7, supplier_name: supplier, date: '2026-11-12', total, owed_to_me: null })

const TXS: Transaction[] = [
  { id: 't1', account_id: 'a2', booking_date: '2026-11-03', amount: '-47.38', currency: 'EUR', description: 'ESSO GAICHEL', counterparty: null, card_last4: '4810', kind: 'payment', status: 'matched', settles_statement_id: null, links: [{ ...doc('d1', 'Esso', '47.38'), status: 'confirmed', score: 0.95 }] },
  { id: 't2', account_id: 'a1', booking_date: '2026-12-06', amount: '-50.20', currency: 'EUR', description: 'VIREMENT NOTE DE FRAIS', counterparty: null, card_last4: null, kind: 'reimbursement', status: 'open', settles_statement_id: null, links: [doc('d2', 'La Table', '35.00'), doc('d3', 'Taxi', '15.20')] },
  { id: 't3', account_id: 'a1', booking_date: '2026-12-02', amount: '-60.00', currency: 'EUR', description: 'SHELL', counterparty: 'Shell', card_last4: null, kind: 'payment', status: 'open', settles_statement_id: null, links: [doc('d4', 'Shell', '60.00')] },
]

function json(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))
}

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  )
}

afterEach(() => {
  window.location.hash = ''
})

describe('bank', () => {
  it('shows movements to handle and confirms pairings', async () => {
    window.location.hash = '#/banque'
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith('/auth/me')) return json(200, ME)
      if (url.endsWith('/bank/accounts') && init?.method === 'POST') return json(422, { detail: [{ msg: 'Value error, Indique seulement les 4 derniers chiffres de la carte' }] })
      if (url.endsWith('/bank/accounts')) return json(200, ACCOUNTS)
      if (url.endsWith('/bank/statements')) return json(200, [])
      if (url.endsWith('/bank/transactions')) return json(200, TXS)
      if (url.includes('/link')) return json(200, { ...TXS[1], status: 'matched' })
      if (url.endsWith('/documents')) return json(200, [])
      return json(404, {})
    })
    vi.stubGlobal('fetch', fetchMock)
    renderApp()

    expect(await screen.findByRole('tab', { name: 'À traiter (2)' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tab', { name: 'Rapprochés (1)' })).toBeInTheDocument()
    const refund = screen.getByText('VIREMENT NOTE DE FRAIS').closest('li')!
    expect(within(refund).getByText(/Remboursement de 2 note/)).toBeInTheDocument()
    await userEvent.click(within(refund).getByRole('button', { name: 'Confirmer le remboursement' }))
    const call = fetchMock.mock.calls.find(([u, i]) => String(u).endsWith('/t2/link') && i?.method === 'POST')!
    expect(JSON.parse(call[1]!.body as string)).toEqual({ document_ids: ['d2', 'd3'], kind: 'reimbursement' })

    const shell = screen.getByText('Shell').closest('li')!
    await userEvent.click(within(shell).getByRole('button', { name: 'C’est lui' }))
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith('/t3/link'))).toBe(true)

    await userEvent.click(screen.getByRole('tab', { name: 'Rapprochés (1)' }))
    expect(screen.getByText('ESSO GAICHEL').closest('li')).toHaveTextContent('Esso')

    // Accounts: the card is shown by its last four digits only.
    expect(screen.getByText(/Carte de crédit ···4810 · débitée sur BIL pro/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Ajouter' }))
    await userEvent.type(screen.getByLabelText('Nom'), 'Visa')
    await userEvent.selectOptions(screen.getByLabelText('Type'), 'credit_card')
    await userEvent.type(screen.getByLabelText('4 derniers chiffres'), '49x40')
    expect(screen.getByLabelText('4 derniers chiffres')).toHaveValue('4940')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('Indique seulement les 4 derniers chiffres de la carte')).toBeInTheDocument()
  })
})

describe('bank filters', () => {
  it('filters the movements of the tab by words, account and direction', async () => {
    window.location.hash = '#/banque'
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.endsWith('/auth/me')) return json(200, ME)
      if (url.endsWith('/bank/accounts')) return json(200, ACCOUNTS)
      if (url.endsWith('/bank/statements')) return json(200, [])
      if (url.endsWith('/bank/transactions')) return json(200, TXS)
      if (url.endsWith('/documents')) return json(200, [])
      return json(404, {})
    }))
    renderApp()

    await screen.findByRole('tab', { name: 'À traiter (2)' })
    expect(screen.getByText('VIREMENT NOTE DE FRAIS')).toBeInTheDocument()
    expect(screen.getByText('Shell')).toBeInTheDocument()

    await userEvent.type(screen.getByRole('searchbox', { name: 'Rechercher un mouvement' }), 'shell')
    expect(screen.queryByText('VIREMENT NOTE DE FRAIS')).not.toBeInTheDocument()
    expect(screen.getByText('Shell')).toBeInTheDocument()
    expect(screen.getByText('1 sur 2 mouvements')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Effacer les filtres' }))
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Compte des mouvements' }), 'a2')
    expect(screen.getByText('Aucun mouvement ne correspond aux filtres.')).toBeInTheDocument()

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Compte des mouvements' }), 'a1')
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Sens' }), 'in')
    expect(screen.getByText('Aucun mouvement ne correspond aux filtres.')).toBeInTheDocument()
  })
})
