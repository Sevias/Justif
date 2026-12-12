export type Mode = 'month' | 'quarter' | 'year' | 'custom'

export const pad = (n: number) => String(n).padStart(2, '0')
const lastDay = (y: number, m: number) => new Date(y, m, 0).getDate()

/** Start and end (ISO dates) of the chosen period; null while the inputs are incomplete. */
export function periodRange(
  mode: Mode,
  v: { month: string; year: string; quarter: string; from: string; to: string },
): { start: string; end: string } | null {
  if (mode === 'custom') return v.from && v.to ? { start: v.from, end: v.to } : null
  const year = Number(v.year)
  if (mode === 'month') {
    const m = /^(\d{4})-(\d{2})$/.exec(v.month)
    if (!m) return null
    return { start: `${m[1]}-${m[2]}-01`, end: `${m[1]}-${m[2]}-${pad(lastDay(Number(m[1]), Number(m[2])))}` }
  }
  if (!year || year < 2000) return null
  if (mode === 'year') return { start: `${year}-01-01`, end: `${year}-12-31` }
  const q = Number(v.quarter)
  const first = (q - 1) * 3 + 1
  return { start: `${year}-${pad(first)}-01`, end: `${year}-${pad(first + 2)}-${pad(lastDay(year, first + 2))}` }
}

