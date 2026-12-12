import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import BankDetail from './BankDetail.tsx'

const SALARY =
  'Payment order · Transfer Remittance Info: Salaires 05-06-07-08 2026 Beneficiary: Stéfanie François ' +
  'Beneficiary account: BE34103022933090 At: NICABEBBXXX - CRELAN SA/NV'

// jsdom has no <dialog> support: a plain open flag is enough to check the behaviour.
beforeAll(() => {
  HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
    this.setAttribute('open', '')
  })
  HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
    this.removeAttribute('open')
  })
})

describe('BankDetail', () => {
  it('shows the headline, and the details open in a dialog from the info button', async () => {
    render(<BankDetail description={SALARY} />)
    expect(screen.getByText('Salaires · Stéfanie François', { selector: '.bank-headline' })).toBeInTheDocument()
    const info = screen.getByRole('button', { name: 'Détails du paiement' })
    await userEvent.click(info)
    expect(HTMLDialogElement.prototype.showModal).toHaveBeenCalled()
    expect(screen.getByText('BE34103022933090')).toBeInTheDocument()
    expect(screen.getByText('Stéfanie François')).toBeInTheDocument()
  })

  it('a plain movement has no info button', () => {
    render(<BankDetail description="Indigo Neo PUTEAUX" />)
    expect(screen.getByText('Indigo Neo PUTEAUX')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Détails du paiement' })).not.toBeInTheDocument()
  })
})
