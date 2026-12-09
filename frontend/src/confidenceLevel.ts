import type { ExtractedField } from './api.ts'

/**
 * Confidence ranges per field: [à vérifier from, sûr from]. Below the first bound the
 * reading is doubtful. An error on an amount goes straight into the accounts, so amounts
 * must be read with more certainty than a type or a payment method, which are easy to
 * spot and cheap to fix. Mirrored in backend/src/justif_api/confidence.py.
 */
export const RANGES: Record<string, readonly [number, number]> = {
  total: [0.7, 0.9],
  vat: [0.7, 0.9],
  date: [0.6, 0.85],
  supplier_vat: [0.6, 0.85],
  paid_by: [0.6, 0.85],
  supplier_name: [0.5, 0.8],
  doc_number: [0.5, 0.8],
  card: [0.5, 0.8],
  category: [0.45, 0.75],
  doc_type: [0.4, 0.7],
  payment_method: [0.4, 0.7],
  currency: [0.4, 0.7],
}
const DEFAULT_RANGE = [0.6, 0.85] as const

export function rangeOf(name?: string): readonly [number, number] {
  return (name && RANGES[name]) || DEFAULT_RANGE
}

/** `validated`: the document was checked and validated, so unedited values are confirmed. */
export function confidenceLevel(
  f: Pick<ExtractedField, 'value' | 'confidence' | 'method'> | undefined,
  validated = false,
  name?: string,
) {
  if (!f || f.value === null || f.value === '') return { key: 'missing', label: 'Non trouvé' }
  if (f.method === 'user') return { key: 'user', label: 'Saisi' }
  if (validated) return { key: 'safe', label: 'Validé' }
  const [check, safe] = rangeOf(name)
  if (f.confidence >= safe) return { key: 'safe', label: 'Sûr' }
  if (f.confidence >= check) return { key: 'check', label: 'À vérifier' }
  return { key: 'doubt', label: 'Douteux' }
}
