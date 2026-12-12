import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createRef } from 'react'
import { describe, expect, it, vi } from 'vitest'
import Scanner, { type ScannerHandle } from './Scanner.tsx'

const photo = (name: string) => new File(['x'], name, { type: 'image/jpeg' })

function setup() {
  const onNew = vi.fn(async () => `doc-${onNew.mock.calls.length}`)
  const onAddFace = vi.fn(async () => {})
  const onDone = vi.fn()
  const ref = createRef<ScannerHandle>()
  render(<Scanner ref={ref} open onNew={onNew} onAddFace={onAddFace} onDone={onDone} />)
  const camera = screen.getByTestId('camera-input')
  const shoot = (file: File) => fireEvent.change(camera, { target: { files: [file] } })
  return { onNew, onAddFace, onDone, shoot, ref }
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

  it('adds the next photo as another page of the last ticket', async () => {
    const user = userEvent.setup()
    const { onNew, onAddFace, shoot } = setup()

    shoot(photo('recto.jpg'))
    await waitFor(() => expect(screen.getByText('Ticket 1')).toBeInTheDocument())
    expect(screen.getByText(/1 page$/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Page suivante du ticket 1' }))
    expect(screen.getByRole('status')).toHaveTextContent('page suivante du ticket 1')
    shoot(photo('verso.jpg'))

    await waitFor(() => expect(onAddFace).toHaveBeenCalledWith('doc-1', expect.any(File)))
    expect(onNew).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument())
    expect(screen.getByText(/2 pages$/)).toBeInTheDocument()
    expect(screen.getByText('Scan · 1 ticket')).toBeInTheDocument()
  })

  it('goes back to a new ticket after a page was added', async () => {
    const user = userEvent.setup()
    const { onNew, onAddFace, shoot } = setup()

    shoot(photo('a.jpg'))
    await waitFor(() => expect(screen.getByText('Ticket 1')).toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: 'Page suivante du ticket 1' }))
    shoot(photo('a2.jpg'))
    await waitFor(() => expect(onAddFace).toHaveBeenCalledOnce())
    await user.click(screen.getByRole('button', { name: 'Ticket suivant' }))
    shoot(photo('b.jpg'))
    await waitFor(() => expect(screen.getByText('Scan · 2 tickets')).toBeInTheDocument())
    expect(onNew).toHaveBeenCalledTimes(2)
  })

  it('shows a failed send and goes on', async () => {
    const onNew = vi.fn(async () => {
      throw new Error('Format non pris en charge')
    })
    render(<Scanner open onNew={onNew} onAddFace={vi.fn()} onDone={vi.fn()} />)
    fireEvent.change(screen.getByTestId('camera-input'), { target: { files: [photo('x.jpg')] } })
    expect(await screen.findByRole('alert')).toHaveTextContent('Format non pris en charge')
    expect(screen.getByRole('button', { name: 'Prendre une photo' })).toBeEnabled()
  })

  it('start() opens the camera at once, before the panel is shown', () => {
    const ref = createRef<ScannerHandle>()
    const props = { onNew: vi.fn(), onAddFace: vi.fn(), onDone: vi.fn() }
    const { rerender } = render(<Scanner ref={ref} open={false} {...props} />)
    const input = screen.getByTestId('camera-input')
    const click = vi.spyOn(input, 'click')
    expect(screen.queryByTestId('scanner')).not.toBeInTheDocument()

    ref.current?.start()
    expect(click).toHaveBeenCalledOnce()

    // Opening the panel must not recreate the input the camera was opened from.
    rerender(<Scanner ref={ref} open {...props} />)
    expect(screen.getByTestId('scanner')).toBeInTheDocument()
    expect(screen.getByTestId('camera-input')).toBe(input)
  })

  it('a new scan starts from zero', async () => {
    const { shoot, ref } = setup()
    shoot(photo('a.jpg'))
    await waitFor(() => expect(screen.getByText('Scan · 1 ticket')).toBeInTheDocument())
    ref.current?.start()
    await waitFor(() => expect(screen.getByText('Scan · 0 ticket')).toBeInTheDocument())
  })
})
