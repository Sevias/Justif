import { describe, expect, it } from 'vitest'
import { parseBankText } from './bankText.ts'

const SALARY =
  'Payment order · Transfer Remittance Info: Salaires 05-06-07-08 2026 Beneficiary: Stéfanie François ' +
  'Beneficiary account: BE34103022933090 At: NICABEBBXXX - CRELAN SA/NV'

describe('parseBankText', () => {
  it('shows the remittance info as headline and labels the details', () => {
    const t = parseBankText(SALARY)
    expect(t.headline).toBe('Salaires · Stéfanie François')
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

  it('without remittance info, the beneficiary is the headline', () => {
    const t = parseBankText('Payment order · Transfer Beneficiary: ACME At: BGLLLULL')
    expect(t.headline).toBe('Acme')
    expect(t.fields.map((f) => f.label)).toEqual(['Type', 'Bénéficiaire', 'Banque'])
  })
})

describe('transfer names (headline rule)', () => {
  const head = (d: string) => parseBankText(d).headline

  it('a reference number as motif: the beneficiary, cleaned', () => {
    expect(head('Payment order · Transfer Remittance Info: 25/7228075 19096941 Beneficiary: AXA ASSURANCES LUXEMBOURG SA At: X')).toBe('AXA Assurances')
    expect(head('Payment order · Transfer Remittance Info: 2505845 Beneficiary: FIDUCIAIRE CABEXCO S.A R.L. At: X')).toBe('Fiduciaire Cabexco')
  })

  it('a speaking motif goes in front of the beneficiary', () => {
    expect(head('Payment order · Standing order Remittance Info: Salaire avril Beneficiary: Stéfanie François At: X')).toBe(
      'Salaire avril · Stéfanie François',
    )
    expect(head('Payment order · Standing order Remittance Info: Don Beneficiary: Observatoire de l\'Environnement Arlon At: X')).toBe(
      "Don · Observatoire de l'Environnement",
    )
  })

  it('the beneficiary already named in the motif is not repeated', () => {
    expect(
      head('Payment order · SEPA Direct Debit Remittance Info: Cotisations CCSS pour 2018 2455 416-99 au 16-03-2026 Beneficiary: CCSS At: X'),
    ).toBe('Cotisations CCSS')
  })

  it('an incoming transfer is named by its payer, without the address', () => {
    expect(
      head('Payment order · Credit By order of: Mme Stefanie Francois  Avenue de Mersch 273 6700 ARLON Belgium Paying bank: NICABEBB - CRELAN SA/NV'),
    ).toBe('Stefanie Francois')
  })

  it('a beneficiary followed by its address keeps the name only', () => {
    expect(head('Payment order · Transfer Beneficiary: Pluxee Rue Du Puits Romain Bertrange 8070 At: X')).toBe('Pluxee')
  })

  it('an all-caps company name reads in lower case with the initial capital', () => {
    expect(head('Payment order · Transfer Beneficiary: ACME SPRL At: X')).toBe('Acme')
  })
})
