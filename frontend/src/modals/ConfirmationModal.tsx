import type { Direction } from '../lib/version'

export interface ConfirmationModalProps {
  dep: string
  fromVersion: string
  toVersion: string
  direction: Direction
  onConfirm: () => void
  onCancel: () => void
}

/** Confirmation modal; explicitly labels upgrade vs downgrade. */
export function ConfirmationModal({
  dep,
  fromVersion,
  toVersion,
  direction,
  onConfirm,
  onCancel,
}: ConfirmationModalProps) {
  const same = direction === 'same'
  const label = same ? 'no change' : direction
  return (
    <div className="modal-backdrop" role="presentation">
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-label={`Confirm ${label}`}
      >
        <h2>Confirm {label}</h2>
        <p>
          {same ? (
            <>
              <strong>{dep}</strong> is already at <strong>{toVersion}</strong>.
            </>
          ) : (
            <>
              {label === 'upgrade' ? 'Upgrade' : 'Downgrade'} <strong>{dep}</strong>{' '}
              <span>{fromVersion}</span> → <span>{toVersion}</span>?
            </>
          )}
        </p>
        <div className="modal-actions">
          <button type="button" onClick={onCancel}>
            Cancel
          </button>
          <button
            type="button"
            className="primary"
            disabled={same}
            onClick={() => {
              if (!same) onConfirm()
            }}
          >
            {same ? 'Confirm' : `Confirm ${label}`}
          </button>
        </div>
      </div>
    </div>
  )
}
