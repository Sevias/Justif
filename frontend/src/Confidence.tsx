import type { ExtractedField } from './api.ts'
import { confidenceLevel, rangeOf } from './confidenceLevel.ts'

export default function ConfidencePill({
  field,
  name,
  validated = false,
}: {
  field: Pick<ExtractedField, 'value' | 'confidence' | 'method'> | undefined
  name?: string
  validated?: boolean
}) {
  const level = confidenceLevel(field, validated, name)
  const read = field && field.method !== 'user' && field.value
  const pct = read && !validated ? ` · ${Math.round(field.confidence * 100)} %` : ''
  const source =
    validated || !field ? '' : field.method === 'memory' ? ' · mémorisé' : field.method === 'computed' ? ' · calculé' : ''
  const [check, safe] = rangeOf(name).map((x) => Math.round(x * 100))
  const scale = `Pour ce champ : sûr dès ${safe} %, à vérifier de ${check} à ${safe} %, douteux sous ${check} %.`
  const title = read
    ? `Lecture automatique : ${Math.round(field.confidence * 100)} % de confiance. ${scale}`
    : `Indice de confiance de la lecture automatique. ${scale}`
  return (
    <span className={`pill ${level.key}`} title={title}>
      {level.label}
      {pct}
      {source}
    </span>
  )
}
