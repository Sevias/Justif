import type { ExtractedField } from './api.ts'

const SAFE = 0.85
const DOUBTFUL = 0.6

export function confidenceLevel(f: Pick<ExtractedField, 'value' | 'confidence' | 'method'> | undefined) {
  if (!f || f.value === null || f.value === '') return { key: 'missing', label: 'Non trouvé' }
  if (f.method === 'user') return { key: 'user', label: 'Saisi' }
  if (f.confidence >= SAFE) return { key: 'safe', label: 'Sûr' }
  if (f.confidence >= DOUBTFUL) return { key: 'check', label: 'À vérifier' }
  return { key: 'doubt', label: 'Douteux' }
}
