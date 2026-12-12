import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App.tsx'
import type { ExportPreview, ExportSettingsOut } from './api.ts'

const ME = { email: 'moi@example.com', role: 'owner', organization: { id: '1', name: 'Lalulu', country: 'LU' } }

const SETTINGS: ExportSettingsOut = {
  account_map: {},
  tax_map: {},
  journal: '',
  categories: [{ key: 'fuel', label: 'Carburant', hint: '60614 Carburants' }],
  rates: ['17.00', '0.00'],
  columns_verified: false,
}

const PREVIEW: ExportPreview = {
  count: 2,
  excluded: 1,
  totals: { EUR: { ht: '100.00', vat: '17.00', ttc: '117.00', sans_detail_tva: '0.00' } },
  anomalies: { error: 1, warning: 1, info: 0 },
  columns_verified: false,
  documents: [
    {
      id: 'd1', date: '2026-03-10', supplier: 'Garage', number: 'F-1', move_type: 'in_invoice', currency: 'EUR',
      total: '117.00', regime: 'National', exported_at: null, excluded: false,
      anomalies: [{ code: 'no_account', severity: 'warning', message: 'Catégorie « Carburant » sans compte' }],
    },
    {
      id: 'd2', date: null, supplier: 'Inconnu', number: '', move_type: 'in_invoice', currency: 'EUR',
      total: '5.00', regime: '', exported_at: null, excluded: true,
      anomalies: [{ code: 'no_date', severity: 'error', message: 'Date manquante' }],
    },
  ],
}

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
  vi.unstubAllGlobals()
})

describe('export screen', () => {
  it('previews, saves the mapping then downloads the ZIP', async () => {
    window.location.hash = '#/export'
    const fetchMock = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith('/auth/me')) return json(200, ME)
      if (url.endsWith('/export/settings') && init?.method === 'PUT') return json(200, { ...SETTINGS, ...JSON.parse(init.body as string) })
      if (url.endsWith('/export/settings')) return json(200, SETTINGS)
      if (url.includes('/export/preview')) return json(200, PREVIEW)
      if (url.endsWith('/export/history')) return json(200, [])
      if (url.includes('/export?') && init?.method === 'POST')
        return Promise.resolve(new Response('zip', { status: 200, headers: { 'Content-Disposition': 'attachment; filename="e.zip"' } }))
      return json(404, {})
    })
    vi.stubGlobal('fetch', fetchMock)
    const created = vi.fn(() => 'blob:x')
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: created, revokeObjectURL: vi.fn() }))
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    renderApp()

    expect(await screen.findByText('Erreurs (documents exclus) (1)')).toBeInTheDocument()
    expect(screen.getAllByRole('status')[0]).toHaveTextContent('2 documents à exporter · 1 exclu')
    expect(screen.getByText(/provisoires/)).toBeInTheDocument()
    expect(screen.getByText(/HT .*100,00.* TVA .*17,00.* TTC .*117,00/)).toBeInTheDocument()
    expect(screen.getByText('Erreurs (documents exclus) (1)')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Procédure d’import dans Odoo' })).toHaveAttribute('href', '#/export/aide')

    await userEvent.type(screen.getByLabelText('Compte pour Carburant'), '6061')
    await userEvent.click(screen.getByRole('button', { name: 'Exporter (ZIP)' }))

    expect(await screen.findByText('Export téléchargé.')).toBeInTheDocument()
    const put = fetchMock.mock.calls.find(([, i]) => i?.method === 'PUT')!
    expect(JSON.parse(put[1]!.body as string).account_map).toEqual({ fuel: '6061' })
    const post = fetchMock.mock.calls.find(([u, i]) => String(u).includes('/export?') && i?.method === 'POST')!
    expect(String(post[0])).toContain('include_exported=false')
    expect(click).toHaveBeenCalled()
  })

  it('shows the import procedure', async () => {
    window.location.hash = '#/export/aide'
    vi.stubGlobal('fetch', vi.fn((url: string) => (url.endsWith('/auth/me') ? json(200, ME) : json(404, {}))))
    renderApp()
    expect(await screen.findByRole('heading', { name: 'Procédure d’import dans Odoo' })).toBeInTheDocument()
    expect(screen.getByText(/Tester avec 5 factures/)).toBeInTheDocument()
  })
})
