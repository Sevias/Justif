import type { ExtractedField } from './api.ts'
import { confidenceLevel } from './confidenceLevel.ts'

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
