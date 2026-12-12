import { describe, expect, it } from 'vitest'
import { periodRange } from './exportPeriod.ts'

const v = { month: '2026-02', year: '2026', quarter: '2', from: '2026-03-05', to: '2026-04-10' }

describe('periodRange', () => {
  it('covers a month, including leap-year February', () => {
    expect(periodRange('month', v)).toEqual({ start: '2026-02-01', end: '2026-02-28' })
    expect(periodRange('month', { ...v, month: '2028-02' })).toEqual({ start: '2028-02-01', end: '2028-02-29' })
  })
  it('covers a quarter and a year', () => {
    expect(periodRange('quarter', v)).toEqual({ start: '2026-04-01', end: '2026-06-30' })
    expect(periodRange('year', v)).toEqual({ start: '2026-01-01', end: '2026-12-31' })
  })
  it('takes free dates and waits for both', () => {
    expect(periodRange('custom', v)).toEqual({ start: '2026-03-05', end: '2026-04-10' })
    expect(periodRange('custom', { ...v, to: '' })).toBeNull()
  })
})
