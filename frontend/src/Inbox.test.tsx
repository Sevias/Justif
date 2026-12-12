import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App.tsx'
import type { DocumentSummary } from './api.ts'

const ME = { email: 'moi@example.com', role: 'owner', organization: { id: '1', name: 'Lalulu', country: 'LU' } }

function doc(id: string, supplier: string, date: string | null, doc_type: string, category: string | null): DocumentSummary {
  return {
    id,
    status: 'needs_review',
    original_filename: `${id}.jpg`,
    created_at: '2026-12-01T10:00:00Z',
    supplier_name: supplier,
    date,
    total: '10.00',
    currency: 'EUR',
    doc_type,
    category,
    to_check: 0,
    has_thumbnail: false,
  }
}

const DOCS = [
  doc('d1', 'Q8 Leudelange', '2026-11-18', 'receipt', 'fuel'),
  doc('d2', 'Coworkly', '2026-11-01', 'invoice', 'rent_office'),
  doc('d3', 'La Tradizione', '2026-10-14', 'receipt', 'restaurant'),
  doc('d4', 'Ticket flou', null, 'receipt', null),
]

const OPTIONS = {
  doc_types: [
    { value: 'receipt', label: 'Ticket', hint: null },
    { value: 'invoice', label: 'Facture', hint: null },
  ],
  payment_methods: [],
  categories: [
    { value: 'fuel', label: 'Carburant', hint: '61' },
    { value: 'restaurant', label: 'Restaurant / repas', hint: '62' },
    { value: 'rent_office', label: 'Loyer / bureau', hint: '61' },
  ],
}

function json(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } }))
}

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  )
}

const names = () => screen.queryAllByRole('link', { name: /Q8|Coworkly|Tradizione|flou/ }).map((a) => a.textContent)

beforeEach(() => {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      if (url.endsWith('/auth/me')) return json(ME)
      if (url.endsWith('/documents/options')) return json(OPTIONS)
      if (url.endsWith('/mail/info')) return json({ enabled: true, address: 'justif@example.net', senders: ['moi@example.com'] })
      if (url.endsWith('/mail/messages'))
        return json([
          { sender: 'x@example.com', subject: 'Fwd: facture', status: 'not_authenticated', detail: null, document_count: 0, created_at: '2026-12-02T09:00:00Z' },
        ])
      if (url.endsWith('/documents')) return json(DOCS)
      if (url.includes('/documents/')) return json({ ...DOCS[0], error: null, fields: {}, vat_lines: [], pages: [] })
      return json({})
    }),
  )
})

afterEach(() => {
  window.location.hash = ''
})

describe('inbox filters', () => {
  it('shows date, type and category chips on each document', async () => {
    renderApp()
    const row = (await screen.findByRole('link', { name: 'Q8 Leudelange' })).closest('li')!
    expect(within(row).getByRole('button', { name: /18\/11\/2026/ })).toBeInTheDocument()
    expect(within(row).getByRole('button', { name: 'Ticket' })).toBeInTheDocument()
    expect(within(row).getByRole('button', { name: 'Carburant' })).toBeInTheDocument()
    const blurry = screen.getByRole('link', { name: 'Ticket flou' }).closest('li')!
    expect(within(blurry).getByRole('button', { name: /Sans date/ })).toBeInTheDocument()
    expect(within(blurry).getByRole('button', { name: 'Non classé' })).toBeInTheDocument()
  })

  it('filters from a menu, with counts, and keeps the filter in the URL', async () => {
    renderApp()
    await screen.findByRole('link', { name: 'Coworkly' })
    await userEvent.click(screen.getByRole('button', { name: 'Type' }))
    const menu = screen.getByRole('group', { name: 'Type' })
    expect(within(menu).getByRole('checkbox', { name: /^Ticket/ }).closest('label')).toHaveTextContent('Ticket3')
    await userEvent.click(within(menu).getByRole('checkbox', { name: /^Facture/ }))
    expect(names()).toEqual(['Coworkly'])
    expect(window.location.hash).toBe('#/?type=invoice')
    expect(screen.getByRole('status')).toHaveTextContent('1 justificatif')
  })

  it('clicking a chip filters on its value; removing the filter shows everything again', async () => {
    renderApp()
    const row = (await screen.findByRole('link', { name: 'La Tradizione' })).closest('li')!
    await userEvent.click(within(row).getByRole('button', { name: /14\/10\/2026/ }))
    expect(window.location.hash).toBe('#/?month=2026-10')
    expect(names()).toEqual(['La Tradizione'])
    await userEvent.click(screen.getByRole('button', { name: 'Retirer le filtre octobre 2026' }))
    expect(names()).toHaveLength(4)
    expect(window.location.hash).toBe('#/')
  })

  it('restores filters and view from the URL, cards grouped by month', async () => {
    window.location.hash = '#/?type=receipt&view=cards'
    renderApp()
    await screen.findByRole('link', { name: 'Q8 Leudelange' })
    const groups = screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'))
    expect(groups).toEqual(['novembre 2026', 'octobre 2026', 'Sans date'])
    expect(names()).toEqual(['Q8 Leudelange', 'La Tradizione', 'Ticket flou'])
    expect(screen.getByRole('button', { name: 'Cartes' })).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(screen.getByRole('button', { name: 'Liste' }))
    expect(window.location.hash).toBe('#/?type=receipt')
  })

  it('searches by supplier, accents ignored', async () => {
    renderApp()
    await screen.findByRole('link', { name: 'Coworkly' })
    await userEvent.type(screen.getByRole('searchbox', { name: 'Rechercher' }), 'trädizione')
    expect(names()).toEqual(['La Tradizione'])
  })

  it('comes back to the same filtered view after opening a document', async () => {
    window.location.hash = '#/?cat=fuel'
    renderApp()
    await userEvent.click(await screen.findByRole('link', { name: 'Q8 Leudelange' }))
    expect(window.location.hash).toBe('#/doc/d1')
    await userEvent.click(await screen.findByRole('button', { name: '← Boîte de réception' }))
    expect(window.location.hash).toBe('#/?cat=fuel')
    expect(await screen.findByRole('link', { name: 'Q8 Leudelange' })).toBeInTheDocument()
  })
})

describe('expense reports', () => {
  it('sums what the company owes for receipts paid personally', async () => {
    const owed = [
      { ...doc('n1', 'Esso', '2026-11-02', 'receipt', 'fuel'), paid_by: 'personal', owed_to_me: '47.38' },
      { ...doc('n2', 'Cactus', '2026-11-03', 'receipt', 'office'), paid_by: 'personal', mixed: true, pro_total: '12.00', owed_to_me: '12.00' },
    ]
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.endsWith('/auth/me')) return json(ME)
        if (url.endsWith('/documents/options')) return json(OPTIONS)
        if (url.endsWith('/documents')) return json([...DOCS, ...owed])
        return json({})
      }),
    )
    renderApp()
    const box = await screen.findByText(/Notes de frais/)
    expect(box).toHaveTextContent('59,38')
    expect(box).toHaveTextContent('2 justificatifs')
    expect(screen.getByText(/Mixte · pro/)).toHaveTextContent('12,00')
    await userEvent.click(within(box).getByRole('button', { name: 'Voir' }))
    expect(window.location.hash).toContain('paid=personal')
  })
})

describe('email ingestion', () => {
  it('shows the forwarding address and why a message was refused', async () => {
    renderApp()
    expect(await screen.findByText('justif@example.net')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Derniers mails reçus/ }))
    const table = await screen.findByRole('table')
    expect(within(table).getByText('Non authentifié')).toBeInTheDocument()
    expect(within(table).getByText(/DKIM\/DMARC/)).toBeInTheDocument() // what to do about it
    // The address is copied even where the clipboard API is missing (plain http).
    const exec = vi.fn(() => true)
    document.execCommand = exec
    await userEvent.click(screen.getByRole('button', { name: 'Copier l’adresse' }))
    expect(exec).toHaveBeenCalledWith('copy')
    expect(screen.getByRole('button', { name: 'Copié ✓' })).toBeInTheDocument()
  })
})

describe('scan', () => {
  it('opens the device camera as soon as "Scanner des tickets" is tapped', async () => {
    renderApp()
    const scan = await screen.findByRole('button', { name: 'Scanner des tickets' })
    const camera = screen.getByTestId('camera-input')
    const open = vi.spyOn(camera, 'click')

    await userEvent.click(scan)

    // The camera input was opened by the tap itself, and is still the same element.
    expect(open).toHaveBeenCalledOnce()
    expect(screen.getByTestId('camera-input')).toBe(camera)
    // The scan screen is there to go on: next ticket, or the same document.
    expect(screen.getByTestId('scanner')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Prendre une photo' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Terminer' })).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Terminer' }))
    expect(screen.queryByTestId('scanner')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Scanner des tickets' })).toBeInTheDocument()
  })
})
