import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import Scanner from './Scanner.tsx'

const photo = (name: string) => new File(['x'], name, { type: 'image/jpeg' })

function setup() {
  const onNew = vi.fn(async () => `doc-${onNew.mock.calls.length}`)
  const onAddFace = vi.fn(async () => {})
  const onDone = vi.fn()
  render(<Scanner onNew={onNew} onAddFace={onAddFace} onDone={onDone} />)
  const camera = screen.getByTestId('camera-input')
  const shoot = (file: File) => fireEvent.change(camera, { target: { files: [file] } })
  return { onNew, onAddFace, onDone, shoot }
}

describe('Scanner', () => {
  it('keeps scanning tickets until Terminer', async () => {
    const user = userEvent.setup()
    const { onNew, onDone, shoot } = setup()

    shoot(photo('a.jpg'))
    await waitFor(() => expect(screen.getByText('Scan · 1 ticket')).toBeInTheDocument())
    shoot(photo('b.jpg'))
    await waitFor(() => expect(screen.getByText('Scan · 2 tickets')).toBeInTheDocument())
    expect(onNew).toHaveBeenCalledTimes(2)

    await user.click(screen.getByRole('button', { name: 'Terminer' }))
    expect(onDone).toHaveBeenCalledOnce()
  })

  it('adds the next photo as the verso of the last ticket', async () => {
    const user = userEvent.setup()
    const { onNew, onAddFace, shoot } = setup()

    shoot(photo('recto.jpg'))
    await waitFor(() => expect(screen.getByText('Ticket 1')).toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: 'Verso du dernier' }))
    expect(screen.getByRole('status')).toHaveTextContent('verso du ticket 1')
    shoot(photo('verso.jpg'))

    await waitFor(() => expect(onAddFace).toHaveBeenCalledWith('doc-1', expect.any(File)))
    expect(onNew).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument())
  })

  it('shows a failed send and goes on', async () => {
    const onNew = vi.fn(async () => {
      throw new Error('Format non pris en charge')
    })
    render(<Scanner onNew={onNew} onAddFace={vi.fn()} onDone={vi.fn()} />)
    fireEvent.change(screen.getByTestId('camera-input'), { target: { files: [photo('x.jpg')] } })
    expect(await screen.findByRole('alert')).toHaveTextContent('Format non pris en charge')
    expect(screen.getByRole('button', { name: 'Ticket suivant' })).toBeEnabled()
  })
})
