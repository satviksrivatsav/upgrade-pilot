import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ConfirmationModal } from '../modals/ConfirmationModal'

afterEach(cleanup)

const base = {
  dep: 'pydantic',
  fromVersion: '1.0.0',
  toVersion: '2.0.0',
  direction: 'upgrade' as const,
}

describe('ConfirmationModal', () => {
  it('labels an upgrade', () => {
    render(<ConfirmationModal {...base} onConfirm={() => {}} onCancel={() => {}} />)
    expect(screen.getAllByText(/upgrade/i).length).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: /confirm upgrade/i })).toBeTruthy()
  })

  it('labels a downgrade', () => {
    render(
      <ConfirmationModal
        {...base}
        direction="downgrade"
        fromVersion="2.0.0"
        toVersion="1.0.0"
        onConfirm={() => {}}
        onCancel={() => {}}
      />,
    )
    expect(screen.getByRole('button', { name: /confirm downgrade/i })).toBeTruthy()
  })

  it('shows dep and version transition', () => {
    render(<ConfirmationModal {...base} onConfirm={() => {}} onCancel={() => {}} />)
    expect(screen.getByText('pydantic')).toBeTruthy()
    expect(screen.getByText('1.0.0')).toBeTruthy()
    expect(screen.getByText('2.0.0')).toBeTruthy()
  })

  it('calls onConfirm on confirm', () => {
    const onConfirm = vi.fn()
    render(<ConfirmationModal {...base} onConfirm={onConfirm} onCancel={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: /confirm upgrade/i }))
    expect(onConfirm).toHaveBeenCalledTimes(1)
  })

  it('calls onCancel on cancel', () => {
    const onCancel = vi.fn()
    render(<ConfirmationModal {...base} onConfirm={() => {}} onCancel={onCancel} />)
    fireEvent.click(screen.getByRole('button', { name: /cancel/i }))
    expect(onCancel).toHaveBeenCalledTimes(1)
  })

  it('blocks confirmation when direction is same', () => {
    const onConfirm = vi.fn()
    render(
      <ConfirmationModal
        {...base}
        direction="same"
        toVersion="1.0.0"
        onConfirm={onConfirm}
        onCancel={() => {}}
      />,
    )
    const btn = screen.getByRole('button', { name: /confirm/i }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    fireEvent.click(btn)
    expect(onConfirm).not.toHaveBeenCalled()
  })
})
