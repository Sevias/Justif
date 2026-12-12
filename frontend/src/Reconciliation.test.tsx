import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App.tsx'
import type { RecMonth, RecMonthSummary } from './api.ts'

const ME = { email: 'moi@example.com', role: 'owner', organization: { id: '1', name: 'Lalulu', country: 'LU' } }

const SUMMARY: RecMonthSummary[] = [
  { month: '2026-10', bank: { card: 1, missing: 1 }, card: { justified: 1, missing: 1 }, missing_amount: '24.00', card_unsettled: 0, orphan_docs: 1 },
  { month: '2024-03', bank: { justified: 4 }, card: {}, missing_amount: '0', card_unsettled: 1, orphan_docs: 0 },
]

const esso = { id: 'd1', supplier_name: 'Esso', date: '2026-09-01', total: '49.96', paid_by: null }

const OCTOBER: RecMonth = {
  month: '2026-10',
  bank: [
    {
      id: 't1',
      date: '2026-10-02',
      amount: '-53.96',
      description: 'Monthly Visa payment · 49403627****4810 19/09/2026',
      state: 'card',
      doc: null,
      account: 'Compte ···9500',
      card: {
        statement_id: 's1',
        card: 'Carte de crédit ···4810',
        closing: '2026-09-19',
        total: '53.96',
        settled: true,
        lines: [
          { id: 'c1', date: '2026-09-01', amount: '-49.96', description: 'ESSO GAICHEL', state: 'justified', doc: esso },
          { id: 'c2', date: '2026-09-03', amount: '-4.00', description: 'Indigo Neo PUTEAUX', state: 'missing', doc: null },
        ],
      },
    },
    { id: 't2', date: '2026-10-05', amount: '-20.00', description: 'Charge package', state: 'missing', doc: null, account: 'Compte ···9500', card: null },
  ],
  card_unsettled: [],
  orphan_docs: [{ id: 'd2', supplier_name: 'Cactus', date: '2026-10-12', total: '12.40', paid_by: null }],
}

function json(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } }))
}

afterEach(() => {
  window.location.hash = ''
})

function renderApp(fetchMock: ReturnType<typeof vi.fn>) {
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  )
}

const api = (extra: (url: string, init?: RequestInit) => Promise<Response> | null = () => null) =>
  vi.fn((url: string, init?: RequestInit) => {
    const hit = extra(url, init)
    if (hit) return hit
    if (url.endsWith('/auth/me')) return json(ME)
    if (url.endsWith('/documents')) return json([{ id: 'x', status: 'needs_review' }])
    if (url.endsWith('/bank/reconciliation')) return json(SUMMARY)
    if (url.includes('/bank/reconciliation/')) return json({ ...OCTOBER, month: url.slice(-7) })
    if (url.endsWith('/ignore') && init?.method === 'POST') return json({})
    if (url.endsWith('/bank/labels')) return json(['Frais bancaires'])
    throw new Error(url)
  })

describe('reconciliation', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('opens on the last 12 months, the latest month beside its list, and works the lines', async () => {
    window.location.hash = '#/reconciliation'
    const fetchMock = api()
    renderApp(fetchMock)

    // Period: the 12 months up to the latest one with bank movements.
    expect(await screen.findByRole('button', { name: '12 derniers mois' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByLabelText('Du')).toHaveValue('2025-11')
    expect(screen.getByLabelText('Au')).toHaveValue('2026-10')
    // One justified line out of three to justify (the card debit itself does not count).
    expect(screen.getAllByText('33 %')).toHaveLength(2) // the period, and its only month with data
    expect(screen.getByText('1 / 3 lignes')).toBeInTheDocument()
    const months = screen.getByRole('navigation', { name: 'Mois de la période' })
    expect(within(months).getAllByRole('button')).toHaveLength(12)
    expect(within(months).getByRole('button', { name: /octobre 2026/ })).toHaveAttribute('aria-current', 'true')
    expect(within(months).getByText('+1 ticket(s)')).toBeInTheDocument()

    // The open month: the card debit opens onto its statement, each line onto its ticket.
    expect(await screen.findByText('Carte de crédit ···4810')).toBeInTheDocument()
    expect(screen.getByText(/= débit ✓/)).toBeInTheDocument()
    expect(screen.getByText('1/2 lignes justifiées')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Esso/ })).toBeInTheDocument()
    expect(screen.getAllByText('Ticket manquant', { selector: 'strong' })).toHaveLength(2)
    expect(screen.getByRole('button', { name: /Cactus/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Mois suivant' })).toBeDisabled()

    // Only what is missing: the justified card line is hidden, the card block stays.
    await userEvent.click(screen.getByRole('button', { name: 'Ce qui manque' }))
    expect(screen.queryByRole('button', { name: /Esso/ })).not.toBeInTheDocument()
    expect(screen.getByText('Indigo Neo PUTEAUX')).toBeInTheDocument()
    // Accepting it without a receipt asks for the reason; the saved reasons are suggested.
    await userEvent.click(screen.getAllByRole('button', { name: 'Pas de ticket attendu' })[0])
    const reason = screen.getByRole('combobox', { name: 'Motif sans ticket' })
    expect(reason).toHaveAttribute('list')
    expect(screen.getByRole('button', { name: 'Valider' })).toBeDisabled()
    await userEvent.type(reason, 'Frais bancaires')
    await userEvent.click(screen.getByRole('button', { name: 'Valider' }))
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/bank/transactions/c2/ignore',
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ ignored: true, label: 'Frais bancaires' }) }),
    )

    // Another month and another period, kept in the URL.
    await userEvent.click(screen.getByRole('button', { name: 'Mois précédent' }))
    expect(window.location.hash).toBe('#/reconciliation?du=2025-11&au=2026-10&mois=2026-09')
    await userEvent.selectOptions(screen.getByLabelText('Du'), '2024-03')
    expect(window.location.hash).toBe('#/reconciliation?du=2024-03&au=2026-10')
    expect(await screen.findByText('débit carte ?')).toBeInTheDocument() // March 2024 is now in the period
    expect(screen.getByText('1 relevé(s) sans débit trouvé')).toBeInTheDocument()
  })

  it('has one account menu that closes on Escape or a click outside', async () => {
    window.location.hash = '#/reconciliation'
    renderApp(api())
    expect(await screen.findByRole('link', { name: /Justificatifs.*1 à vérifier/ })).toBeInTheDocument()
    const menuButton = screen.getByRole('button', { name: /Lalulu/ })
    expect(screen.queryByRole('button', { name: 'Se déconnecter' })).not.toBeInTheDocument()

    await userEvent.click(menuButton)
    expect(screen.getByRole('menu', { name: 'Compte' })).toBeInTheDocument()
    expect(screen.getByText(/moi@example.com/)).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    expect(menuButton).toHaveFocus()

    await userEvent.click(menuButton)
    await userEvent.click(screen.getByRole('heading', { name: 'Réconciliation' }))
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()

    await userEvent.click(menuButton)
    await userEvent.click(screen.getByRole('menuitem', { name: 'Mon compte' }))
    expect(window.location.hash).toBe('#/profil')
  })
})
