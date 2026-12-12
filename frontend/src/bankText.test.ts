import { describe, expect, it } from 'vitest'
import { parseBankText } from './bankText.ts'

const SALARY =
  'Payment order · Transfer Remittance Info: Salaires 05-06-07-08 2026 Beneficiary: Stéfanie François ' +
  'Beneficiary account: BE34103022933090 At: NICABEBBXXX - CRELAN SA/NV'

describe('parseBankText', () => {
  it('shows the remittance info as headline and labels the details', () => {
    const t = parseBankText(SALARY)
    expect(t.headline).toBe('Salaires 05-06-07-08 2026')
    expect(t.fields).toEqual([
      { label: 'Type', value: 'Payment order · Transfer' },
      { label: 'Motif', value: 'Salaires 05-06-07-08 2026' },
      { label: 'Bénéficiaire', value: 'Stéfanie François' },
      { label: 'Compte bénéficiaire', value: 'BE34103022933090' },
      { label: 'Banque', value: 'NICABEBBXXX - CRELAN SA/NV' },
    ])
  })

  it('keeps plain texts whole, without details', () => {
    expect(parseBankText('Indigo Neo PUTEAUX')).toEqual({ headline: 'Indigo Neo PUTEAUX', fields: [] })
  })

  it('without remittance info, the headline is the whole text', () => {
    const t = parseBankText('Payment order · Transfer Beneficiary: ACME At: BGLLLULL')
    expect(t.headline).toBe('Payment order · Transfer Beneficiary: ACME At: BGLLLULL')
    expect(t.fields.map((f) => f.label)).toEqual(['Type', 'Bénéficiaire', 'Banque'])
  })
})
