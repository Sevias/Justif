import type { ExtractedField } from './api.ts'

const SAFE = 0.85
const DOUBTFUL = 0.6

function confidenceLevel(f: Pick<ExtractedField, 'value' | 'confidence' | 'method'> | undefined) {
  if (!f || f.value === null || f.value === '') return { key: 'missing', label: 'Non trouvé' }
  if (f.method === 'user') return { key: 'user', label: 'Saisi' }
  if (f.confidence >= SAFE) return { key: 'safe', label: 'Sûr' }
  if (f.confidence >= DOUBTFUL) return { key: 'check', label: 'À vérifier' }
  return { key: 'doubt', label: 'Douteux' }
}

export default function ConfidencePill({ field }: { field: Pick<ExtractedField, 'value' | 'confidence' | 'method'> | undefined }) {
  const level = confidenceLevel(field)
  const pct = field && field.method !== 'user' && field.value ? ` · ${Math.round(field.confidence * 100)} %` : ''
  const source = field?.method === 'memory' ? ' · mémorisé' : field?.method === 'computed' ? ' · calculé' : ''
  return (
    <span className={`pill ${level.key}`} title="Indice de confiance de la lecture automatique">
      {level.label}
      {pct}
      {source}
    </span>
  )
}
