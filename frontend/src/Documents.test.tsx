import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App.tsx'
import type { DocumentDetail } from './api.ts'

const ME = { email: 'moi@example.com', role: 'owner', organization: { id: '1', name: 'Lalulu', country: 'LU' } }

const DOC: DocumentDetail = {
  id: 'd1',
  status: 'needs_review',
  original_filename: 'ticket.jpg',
  created_at: '2026-12-08T10:00:00Z',
  supplier_name: 'Q8-STATION',
  date: '2026-11-03',
  total: '35.14',
  currency: 'EUR',
  doc_type: 'receipt',
  category: 'fuel',
  to_check: 2,
  has_thumbnail: true,
  error: null,
  content_type: 'image/jpeg',
  pages: [{ index: 0, width: 900, height: 1600, clean_method: 'paper' }],
  fields: {
    supplier_name: { value: 'Q8-STATION', confidence: 0.45, method: 'rule', page_index: 0, bbox: [0.1, 0.1, 0.5, 0.15] },
    date: { value: '2026-11-03', confidence: 0.92, method: 'rule', page_index: 0, bbox: [0.1, 0.3, 0.4, 0.33] },
    total: { value: '35.14', confidence: 0.95, method: 'rule', page_index: 0, bbox: [0.1, 0.4, 0.9, 0.43] },
    supplier_vat: { value: null, confidence: 0, method: 'rule', page_index: null, bbox: null },
    category: { value: 'fuel', confidence: 0.7, method: 'rule', page_index: null, bbox: null },
  },
  vat_lines: [{ rate: '17.00', base: '30.03', vat: '5.11', confidence: 0.95, bbox: null }],
}

const OPTIONS = {
  doc_types: [{ value: 'receipt', label: 'Ticket', hint: null }],
  payment_methods: [{ value: 'card', label: 'Carte', hint: null }],
  categories: [
    { value: 'fuel', label: 'Carburant', hint: '61' },
    { value: 'restaurant', label: 'Restaurant', hint: '62' },
  ],
}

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

afterEach(() => {
  window.location.hash = ''
})

describe('documents', () => {
  it('uploads photos and lists them with their key fields', async () => {
    let uploaded = false
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith('/auth/me')) return json(200, ME)
      if (url.endsWith('/documents') && init?.method === 'POST') {
        uploaded = true
        return json(201, [{ id: 'd1', original_filename: 'ticket.jpg', duplicate: false }])
      }
      if (url.endsWith('/documents')) return json(200, uploaded ? [DOC] : [])
      if (url.endsWith('/documents/options')) return json(200, OPTIONS)
      return json(404, {})
    })
    vi.stubGlobal('fetch', fetchMock)
    renderApp()
    await screen.findByText('Aucun justificatif pour l’instant.')

    const file = new File(['jpeg'], 'ticket.jpg', { type: 'image/jpeg' })
    await userEvent.upload(screen.getByTestId('file-input'), file)

    expect(await screen.findByText('Q8-STATION')).toBeInTheDocument()
    expect(screen.getByText('À vérifier · 2')).toBeInTheDocument()
    const [, init] = fetchMock.mock.calls.find(([, i]) => i?.method === 'POST')!
    expect(init!.body).toBeInstanceOf(FormData)
    expect((init!.body as FormData).getAll('files')).toHaveLength(1)
    expect(new Headers(init!.headers).has('Content-Type')).toBe(false) // browser sets the boundary
  })

  it('shows confidence per field and saves only what was edited', async () => {
    window.location.hash = '#/doc/d1'
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith('/auth/me')) return json(200, ME)
      if (url.endsWith('/documents/options')) return json(200, OPTIONS)
      if (url.endsWith('/documents/d1') && init?.method === 'PATCH') return json(200, { ...DOC, status: 'validated' })
      if (url.endsWith('/documents/d1')) return json(200, DOC)
      if (url.endsWith('/documents')) return json(200, [DOC])
      return json(404, {})
    })
    vi.stubGlobal('fetch', fetchMock)
    renderApp()

    const supplier = await screen.findByLabelText('Fournisseur')
    const head = (label: string) => screen.getByText(label, { selector: 'label' }).parentElement!
    expect(within(head('Fournisseur')).getByText(/Douteux/)).toBeInTheDocument()
    expect(within(head('Total TTC')).getByText(/Sûr/)).toBeInTheDocument()
    expect(screen.queryByLabelText('N° TVA fournisseur')).not.toBeInTheDocument() // details folded: nothing doubtful
    await userEvent.click(screen.getByRole('button', { name: /Détails/ }))
    expect(within(head('N° TVA fournisseur')).getByText('Non trouvé')).toBeInTheDocument()
    expect(within(head('Catégorie')).getByText(/À vérifier/)).toBeInTheDocument()

    await userEvent.clear(supplier)
    await userEvent.type(supplier, 'Q8 Leudelange')
    expect(within(head('Fournisseur')).getByText('Saisi')).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByLabelText('Catégorie'), 'restaurant')
    await userEvent.click(screen.getByRole('button', { name: 'Valider' }))
    // Only document waiting: back to the inbox.
    await vi.waitFor(() => expect(window.location.hash).toBe('#/'))

    const patch = fetchMock.mock.calls.find(([, i]) => i?.method === 'PATCH')!
    expect(JSON.parse(patch[1]!.body as string)).toEqual({
      fields: { supplier_name: 'Q8 Leudelange', category: 'restaurant' },
      validate: true,
    })
  })

  it('outlines the zones read on the image; a click edits the field', async () => {
    window.location.hash = '#/doc/d1'
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.endsWith('/auth/me')) return json(200, ME)
        if (url.endsWith('/documents/options')) return json(200, OPTIONS)
        if (url.endsWith('/documents/d1')) return json(200, DOC)
        return json(404, {})
      }),
    )
    renderApp()
    const zone = await screen.findByRole('button', { name: 'Modifier : Fournisseur' })
    expect(zone).toHaveClass('zone', 'doubt')
    expect(screen.getByRole('button', { name: 'Modifier : Total' })).toHaveClass('safe')
    await userEvent.click(zone)
    expect(screen.getByLabelText('Fournisseur')).toHaveFocus()
    expect(zone).toHaveClass('active')
    await userEvent.click(screen.getByRole('button', { name: 'Zones' }))
    expect(screen.queryByRole('button', { name: 'Modifier : Total' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Modifier : Fournisseur' })).toBeInTheDocument() // the active one stays
  })

  it('validates and moves on to the next document to check', async () => {
    window.location.hash = '#/doc/d1'
    const d2 = {
      ...DOC,
      id: 'd2',
      supplier_name: 'Coworkly',
      fields: { ...DOC.fields, supplier_name: { ...DOC.fields.supplier_name!, value: 'Coworkly' } },
    }
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, init?: RequestInit) => {
        if (url.endsWith('/auth/me')) return json(200, ME)
        if (url.endsWith('/documents/options')) return json(200, OPTIONS)
        if (url.endsWith('/documents/d1') && init?.method === 'PATCH') return json(200, { ...DOC, status: 'validated' })
        if (url.endsWith('/documents/d1')) return json(200, DOC)
        if (url.endsWith('/documents/d2')) return json(200, d2)
        if (url.endsWith('/documents')) return json(200, [DOC, d2])
        return json(404, {})
      }),
    )
    renderApp()
    expect(await screen.findByText('À vérifier · 1 sur 2')).toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: 'Valider et suivant →' }))
    await vi.waitFor(() => expect(window.location.hash).toBe('#/doc/d2'))
    expect(await screen.findByRole('heading', { name: 'Coworkly' })).toBeInTheDocument()
  })

  it('crops by hand: corners, quarter turn, then re-renders', async () => {
    window.location.hash = '#/doc/d1'
    const crop = [
      [0.1, 0.05],
      [0.9, 0.05],
      [0.9, 0.95],
      [0.1, 0.95],
    ]
    const doc = { ...DOC, pages: [{ ...DOC.pages[0], crop, version: 2 }] }
    const fetchMock = vi.fn((url: string, _init?: RequestInit) => {
      if (url.endsWith('/auth/me')) return json(200, ME)
      if (url.endsWith('/documents/options')) return json(200, OPTIONS)
      if (url.endsWith('/crop')) return json(202, null)
      if (url.endsWith('/documents/d1')) return json(200, doc)
      return json(404, {})
    })
    vi.stubGlobal('fetch', fetchMock)
    renderApp()
    expect(await screen.findByAltText('ticket.jpg')).toHaveAttribute('src', '/api/documents/d1/pages/0/display?v=2')
    await userEvent.click(screen.getByRole('button', { name: 'Recadrer' }))
    expect(screen.getByAltText('Photo d’origine à recadrer')).toHaveAttribute('src', '/api/documents/d1/pages/0/original')
    expect(screen.getAllByRole('button', { name: /^Coin / })).toHaveLength(4)
    await userEvent.click(screen.getByRole('button', { name: 'Coin haut gauche' }))
    await userEvent.keyboard('{ArrowRight}{ArrowRight}')
    await userEvent.click(screen.getByRole('button', { name: '↻ Pivoter' }))
    await userEvent.click(screen.getByRole('button', { name: 'Appliquer' }))

    const put = fetchMock.mock.calls.find(([, i]) => i?.method === 'PUT')!
    expect(put[0]).toBe('/api/documents/d1/pages/0/crop')
    const { quad } = JSON.parse(put[1]!.body as string) as { quad: number[][] }
    expect(quad[0]).toEqual([0.1, 0.95]) // bottom-left is now the top-left
    expect(quad[1][0]).toBeCloseTo(0.11)
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'PATCH')).toBe(false) // nothing to save
  })

  it('a validated document shows its values as confirmed, not as doubtful', async () => {
    window.location.hash = '#/doc/d1'
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.endsWith('/auth/me')) return json(200, ME)
        if (url.endsWith('/documents/options')) return json(200, OPTIONS)
        if (url.endsWith('/documents/d1')) return json(200, { ...DOC, status: 'validated' })
        return json(404, {})
      }),
    )
    renderApp()
    await screen.findByLabelText('Fournisseur')
    expect(screen.getByText(/Vérifié et validé/)).toBeInTheDocument()
    const head = (label: string) => screen.getByText(label, { selector: 'label' }).parentElement!
    expect(within(head('Fournisseur')).getByText('Validé')).toBeInTheDocument()
    expect(screen.queryByText(/Douteux|À vérifier ·/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Modifier : Fournisseur' })).toHaveClass('safe')
  })

  it('keeps only the professional rows of a mixed receipt', async () => {
    window.location.hash = '#/doc/d1'
    const items = [
      { row: 4, text: 'HIQ DIESEL 31.05 EUR', amount: '31.05', box: [0.1, 0.5, 0.9, 0.53] },
      { row: 6, text: 'KINDER BUENO 4.09 EUR', amount: '4.09', box: [0.1, 0.56, 0.9, 0.59] },
    ]
    const doc = {
      ...DOC,
      pages: [{ ...DOC.pages[0], items }],
      fields: { ...DOC.fields, paid_by: { value: 'personal', confidence: 0.95, method: 'memory', page_index: null, bbox: null } },
    }
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith('/auth/me')) return json(200, ME)
      if (url.endsWith('/documents/options')) return json(200, { ...OPTIONS, paid_by: [{ value: 'personal', label: 'Moi (note de frais)' }] })
      if (url.endsWith('/documents/d1') && init?.method === 'PATCH') return json(200, doc)
      if (url.endsWith('/documents/d1')) return json(200, doc)
      return json(404, {})
    })
    vi.stubGlobal('fetch', fetchMock)
    renderApp()
    expect(await screen.findByText(/la société te doit/)).toHaveTextContent('35,14')
    await userEvent.click(screen.getByRole('button', { name: 'Mixte' }))
    // Ticking happens on the image: the rows replace the field zones.
    expect(screen.queryByRole('button', { name: /^Modifier :/ })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Perso : HIQ DIESEL 31.05 EUR' }))
    expect(screen.getByRole('button', { name: 'Pro : HIQ DIESEL 31.05 EUR' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText(/la société te doit/)).toHaveTextContent('31,05')
    expect(screen.getByText('Perso', { selector: 'dt' }).nextElementSibling).toHaveTextContent('4,09')
    // 17 % included in 31.05 -> 4.51 of VAT
    expect(screen.getByText(/dont TVA/)).toHaveTextContent('4,51')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))

    const patch = fetchMock.mock.calls.find(([, i]) => i?.method === 'PATCH')!
    expect(JSON.parse(patch[1]!.body as string)).toEqual({
      fields: {},
      split: { mode: 'lines', lines: [{ page: 0, row: 4, rate: '17' }] },
      validate: false,
    })
  })

  it('switches between the cleaned image and the original photo', async () => {
    window.location.hash = '#/doc/d1'
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.endsWith('/auth/me')) return json(200, ME)
        if (url.endsWith('/documents/options')) return json(200, OPTIONS)
        if (url.endsWith('/documents/d1')) return json(200, DOC)
        return json(404, {})
      }),
    )
    renderApp()
    const img = await screen.findByAltText('ticket.jpg')
    expect(img).toHaveAttribute('src', '/api/documents/d1/pages/0/display')
    await userEvent.click(screen.getByRole('button', { name: 'Photo d’origine' }))
    expect(img).toHaveAttribute('src', '/api/documents/d1/pages/0/original')
    expect(screen.getByRole('link', { name: 'Télécharger' })).toHaveAttribute('href', '/api/documents/d1/pages/0/archive')
  })

  it('warns when VAT lines do not add up to the total', async () => {
    window.location.hash = '#/doc/d1'
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.endsWith('/auth/me')) return json(200, ME)
        if (url.endsWith('/documents/options')) return json(200, OPTIONS)
        if (url.endsWith('/documents/d1')) return json(200, DOC)
        return json(404, {})
      }),
    )
    renderApp()
    const base = await screen.findByLabelText('Base ligne 1')
    expect(screen.queryByText(/ne correspondent pas/)).not.toBeInTheDocument()
    await userEvent.clear(base)
    await userEvent.type(base, '31,03')
    expect(screen.getByText(/ne correspondent pas au total/)).toBeInTheDocument()
  })
})
