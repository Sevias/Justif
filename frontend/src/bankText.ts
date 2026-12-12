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
  'By order of': 'Donneur d’ordre',
  'Beneficiary account': 'Compte bénéficiaire',
  At: 'Banque',
}

// Longer labels first, so "Beneficiary account" is not read as "Beneficiary".
const LABEL_RE = /\b(Remittance Info|Beneficiary account|Beneficiary|By order of|At):\s*/g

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

  const motif = fields.find((f) => f.label === 'Motif')?.value
  const bene =
    fields.find((f) => f.label === 'Bénéficiaire')?.value ?? fields.find((f) => f.label === 'Donneur d’ordre')?.value
  return { headline: headlineOf(motif, bene) ?? text, fields }
}

/**
 * Names that recur in the bank's texts, matched on their folded text (see fold()). The
 * first match wins: put the more specific ones first.
 */
const KNOWN: [RegExp, string][] = [
  [/\bccss\b|centre commun securite sociale/, 'CCSS'],
  [/post telecom/, 'Post Telecom'],
  [/observatoire de l.?environnement|observatoire environnement/, "Observatoire de l'Environnement"],
  [/4 eyes group/, '4 Eyes Group'],
  [/coworkly/, 'Coworkly'],
  [/axa assurances/, 'AXA Assurances'],
  [/baloise/, 'Baloise Assurances'],
  [/cabexco/, 'Fiduciaire Cabexco'],
  [/chambre de commerce/, 'Chambre de commerce'],
  [/douanes/, 'Douanes & Accises'],
  [/police grand.?ducale/, 'Police Grand-Ducale'],
  [/tresorerie de l.etat/, "Trésorerie de l'État"],
  [/ulule/, 'Ulule'],
]

const LEGAL = /\b(s\.?a\.?r\.?l\.?(-s)?|s\.?a\.?s?|sprl|sas|asbl|gmbh|luxembourg|luxbg|belgium|sarl-s|arlon|leudelange|mme|mr|m)\b\.?/gi
const STREET = /^(avenue|av|rue|route|place|boulevard|chemin|allee|impasse|square)$/i
const STOP = new Set(['de', 'du', 'des', 'la', 'le', 'les', 'au', 'pour', 'et', 'en', 'sur'])

/** Accents and case removed, for matching only. */
function fold(s: string): string {
  return s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
}

/** The name part of a text: what comes before a number or a street, when the bank adds an address. */
function withoutAddress(text: string): string {
  const words = text.trim().split(/\s+/)
  const cut = words.findIndex((w, i) => i > 0 && (/\d/.test(w) || STREET.test(w)))
  return (cut > 0 ? words.slice(0, cut) : words).join(' ')
}

/** The beneficiary as a name: known name if any, else the legal form and the place removed. */
export function beneficiaryName(bene: string): string {
  const folded = fold(bene)
  for (const [re, label] of KNOWN) if (re.test(folded)) return label
  const clean = withoutAddress(bene).replace(LEGAL, ' ').replace(/[.,]/g, ' ').replace(/\s+/g, ' ').trim()
  const words = clean.split(' ')
  // An all-capitals name reads better in lower case, with the initial capital.
  const allCaps = clean === clean.toUpperCase() && clean.length > 3
  const out = allCaps ? words.map((w) => w.charAt(0) + w.slice(1).toLowerCase()) : words
  return out.join(' ').replace(/\s+-\s*$/, '').trim() || bene
}

/** The motif when it says something: words, not a number. Short, without filler words. */
function speakingMotif(motif: string): string | null {
  const words = motif
    .replace(LEGAL, ' ')
    .split(/\s+/)
    .filter((w) => /[a-zA-ZÀ-ÿ]{2,}/.test(w) && !/\d/.test(w))
    .filter((w) => !STOP.has(fold(w)))
  return words.length > 0 ? words.slice(0, 4).join(' ') : null
}

/**
 * What a transfer is called: the motif when it says something ("Salaire avril"), in front
 * of the beneficiary; the beneficiary alone when the motif is a reference number or when
 * the beneficiary is already in the motif.
 */
function headlineOf(motif: string | undefined, bene: string | undefined): string | null {
  const name = bene ? beneficiaryName(bene) : null
  const say = motif ? speakingMotif(motif) : null
  if (say && name) {
    return fold(say).includes(fold(name)) ? say : `${say} · ${name}`
  }
  return name ?? say ?? null
}
