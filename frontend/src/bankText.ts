/**
 * A bank movement's text, as the bank writes it: "Payment order · Transfer Remittance Info:
 * Salaires 05-06-07-08 2026 Beneficiary: Stéfanie François Beneficiary account: BE34… At: …".
 * The headline is what identifies the payment; the labelled fields are the details.
 */

export interface BankText {
  /** What to show at a glance: the remittance info when the bank gives one, else the text. */
  headline: string
  /** Labelled details in the bank's order (empty when the text has no labels). */
  fields: { label: string; value: string }[]
}

const LABELS: Record<string, string> = {
  'Remittance Info': 'Motif',
  Beneficiary: 'Bénéficiaire',
  'Beneficiary account': 'Compte bénéficiaire',
  At: 'Banque',
}

// Longer labels first, so "Beneficiary account" is not read as "Beneficiary".
const LABEL_RE = /\b(Remittance Info|Beneficiary account|Beneficiary|At):\s*/g

export function parseBankText(description: string): BankText {
  const text = description.trim()
  const hits = [...text.matchAll(LABEL_RE)]
  if (hits.length === 0) return { headline: text, fields: [] }

  const fields: BankText['fields'] = []
  const lead = text.slice(0, hits[0].index).replace(/\s+/g, ' ').trim()
  if (lead) fields.push({ label: 'Type', value: lead.replace(/^[·\s]+|[·\s]+$/g, '') })

  hits.forEach((hit, i) => {
    const start = (hit.index ?? 0) + hit[0].length
    const end = i + 1 < hits.length ? (hits[i + 1].index ?? text.length) : text.length
    const value = text.slice(start, end).trim()
    if (value) fields.push({ label: LABELS[hit[1]], value })
  })

  const motif = fields.find((f) => f.label === 'Motif')
  return { headline: motif?.value ?? text, fields }
}
