import type { ExtractedField } from './api.ts'
import { confidenceLevel } from './confidenceLevel.ts'

export default function ConfidencePill({
  field,
  validated = false,
}: {
  field: Pick<ExtractedField, 'value' | 'confidence' | 'method'> | undefined
  validated?: boolean
}) {
  const level = confidenceLevel(field, validated)
  const read = field && field.method !== 'user' && field.value
  const pct = read && !validated ? ` · ${Math.round(field.confidence * 100)} %` : ''
  const source =
    validated || !field ? '' : field.method === 'memory' ? ' · mémorisé' : field.method === 'computed' ? ' · calculé' : ''
  const title = read
    ? `Lecture automatique : ${Math.round(field.confidence * 100)} % de confiance`
    : 'Indice de confiance de la lecture automatique'
  return (
    <span className={`pill ${level.key}`} title={title}>
      {level.label}
      {pct}
      {source}
    </span>
  )
}
