import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import BankDetail from './BankDetail.tsx'

const SALARY =
  'Payment order · Transfer Remittance Info: Salaires 05-06-07-08 2026 Beneficiary: Stéfanie François ' +
  'Beneficiary account: BE34103022933090 At: NICABEBBXXX - CRELAN SA/NV'

describe('BankDetail', () => {
  it('shows the headline only, and opens the details with the info button', async () => {
    render(<BankDetail description={SALARY} />)
    expect(screen.getByText('Salaires 05-06-07-08 2026')).toBeInTheDocument()
    expect(screen.queryByText('BE34103022933090')).not.toBeInTheDocument()
    const info = screen.getByRole('button', { name: 'Détails du paiement' })
    expect(info).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(info)
    expect(info).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('BE34103022933090')).toBeInTheDocument()
    expect(screen.getByText('Stéfanie François')).toBeInTheDocument()
  })

  it('a plain movement has no info button', () => {
    render(<BankDetail description="Indigo Neo PUTEAUX" />)
    expect(screen.getByText('Indigo Neo PUTEAUX')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Détails du paiement' })).not.toBeInTheDocument()
  })
})
