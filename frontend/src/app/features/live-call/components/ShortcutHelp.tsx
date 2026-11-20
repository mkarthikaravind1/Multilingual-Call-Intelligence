import { useEffect, useRef } from 'react'

import { SHORTCUT_KEYS } from '../liveShortcuts'

type ShortcutHelpProps = {
  onClose: () => void
  enabled: boolean
  onEnabledChange: (enabled: boolean) => void
}

// The live screen's keyboard shortcuts, and the switch that turns them off.
// Non-modal: the call keeps updating behind it.
export function ShortcutHelp({ onClose, enabled, onEnabledChange }: ShortcutHelpProps) {
  const closeRef = useRef<HTMLButtonElement | null>(null)

  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null
    closeRef.current?.focus()
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      window.removeEventListener('keydown', handleKeyDown)
      // Back to where the reader was, if that is still on the page.
      if (opener && document.contains(opener)) opener.focus()
    }
  }, [onClose])

  return (
    <div className="panel shortcut-help" role="dialog" aria-labelledby="shortcut-help-title">
      <div className="shortcut-help__heading">
        <h4 id="shortcut-help-title">Keyboard shortcuts</h4>
        <button
          ref={closeRef}
          type="button"
          className="button button--secondary"
          onClick={onClose}
        >
          Close
        </button>
      </div>

      <dl className="shortcut-help__list">
        {SHORTCUT_KEYS.map(({ keys, action }) => (
          <div key={keys} className="shortcut-help__row">
            <dt>
              <kbd>{keys}</kbd>
            </dt>
            <dd>{action}</dd>
          </div>
        ))}
      </dl>

      <p className="customer-panel__muted">Not while typing in a box.</p>

      <label className="shortcut-help__switch">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(event) => onEnabledChange(event.target.checked)}
        />
        Use keyboard shortcuts
      </label>
    </div>
  )
}
