import type { DocumentDetail, ReceiptItem, SplitIn } from './api.ts'

/** Mixed receipts: what the person chose, and the patch sent to the API. */

export interface SplitState {
  mode: 'all' | 'lines' | 'manual'
  lines: Record<string, string | null> // "page:row" -> VAT rate of the row
  total: string
  rate: string
}

export const LU_RATES = ['17', '14', '8', '3', '0']

export const itemKey = (page: number, row: number) => `${page}:${row}`

export const rateText = (r: string | number | null | undefined) => (r === null || r === undefined ? null : String(Number(r)))

export function initialSplit(doc: DocumentDetail): SplitState {
  const s = doc.pro_split
  if (!s) return { mode: 'all', lines: {}, total: '', rate: defaultRate(doc) }
  return {
    mode: s.mode,
    lines: Object.fromEntries(s.lines.map((l) => [itemKey(l.page, l.row), rateText(l.rate)])),
    total: s.mode === 'manual' ? s.total : '',
    rate: rateText(s.manual_rate) ?? defaultRate(doc),
  }
}

/** The VAT rate a newly ticked row gets: the receipt's own rate when there is one. */
export function defaultRate(doc: DocumentDetail): string {
  return rateText(doc.vat_lines[0]?.rate) ?? '17'
}

export function toPatch(s: SplitState): SplitIn | null {
  if (s.mode === 'all') return null
  if (s.mode === 'manual') return { mode: 'manual', total: s.total.replace(',', '.'), rate: s.rate }
  return {
    mode: 'lines',
    lines: Object.entries(s.lines).map(([k, rate]) => {
      const [page, row] = k.split(':').map(Number)
      return { page, row, rate }
    }),
  }
}

export function itemsOf(doc: DocumentDetail): Map<string, ReceiptItem & { page: number }> {
  return new Map(doc.pages.flatMap((p) => (p.items ?? []).map((it) => [itemKey(p.index, it.row), { ...it, page: p.index }])))
}
