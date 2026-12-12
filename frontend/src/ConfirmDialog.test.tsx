import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import ConfirmDialog from './ConfirmDialog.tsx'

describe('ConfirmDialog', () => {
  it('starts on cancel, so Enter does not confirm', async () => {
    const onConfirm = vi.fn()
    const onCancel = vi.fn()
    render(
      <ConfirmDialog title="Supprimer ?" confirmLabel="Supprimer définitivement" danger onConfirm={onConfirm} onCancel={onCancel}>
        <p>Irréversible.</p>
      </ConfirmDialog>,
    )
    expect(screen.getByRole('alertdialog', { name: 'Supprimer ?' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Annuler' })).toHaveFocus()
    const user = userEvent.setup()
    await user.keyboard('{Enter}')
    expect(onCancel).toHaveBeenCalledTimes(1)
    expect(onConfirm).not.toHaveBeenCalled()
  })

  it('confirms on the danger button and cancels on Escape', async () => {
    const onConfirm = vi.fn()
    const onCancel = vi.fn()
    render(
      <ConfirmDialog title="Supprimer ?" confirmLabel="Supprimer définitivement" danger onConfirm={onConfirm} onCancel={onCancel}>
        <p>Irréversible.</p>
      </ConfirmDialog>,
    )
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Supprimer définitivement' }))
    expect(onConfirm).toHaveBeenCalledTimes(1)
    await user.keyboard('{Escape}')
    expect(onCancel).toHaveBeenCalledTimes(1)
  })
})
