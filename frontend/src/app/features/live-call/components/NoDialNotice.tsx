// Shown by Start new call when this page cannot ring phones for the
// signed-in user, so a call is never opened without them asking for one.

type NoDialNoticeProps = {
  // The server's reason; null when it could not be checked.
  reason: string | null
  isStarting: boolean
  onRecordWithoutDialling: () => void
  onCancel: () => void
}

function explain(reason: string | null): string {
  switch (reason) {
    case 'no_dial_target':
      return 'Your account has no phone, so this page cannot ring the customer. Ask an administrator to add a dial target to your account.'
    case 'not_configured':
      return 'The phone system is not set up on this server, so calls cannot be placed from here.'
    case 'role':
      return 'Your role does not take calls.'
    default:
      return 'Could not check whether your phone can place calls. Reload the page to try again.'
  }
}

export function NoDialNotice({
  reason,
  isStarting,
  onRecordWithoutDialling,
  onCancel,
}: NoDialNoticeProps) {
  const canRecord = reason !== 'role'

  return (
    <div className="live-call__call-selector live-call__dialer" role="status">
      <p className="live-call__dialer-notice">{explain(reason)}</p>
      {canRecord && (
        <button type="button" disabled={isStarting} onClick={onRecordWithoutDialling}>
          {isStarting ? 'Starting…' : 'Record a call without dialling'}
        </button>
      )}
      <button
        type="button"
        className="live-call__secondary-button"
        disabled={isStarting}
        onClick={onCancel}
      >
        Cancel
      </button>
      {canRecord && (
        <p className="live-call__dialer-hint">
          Opens a call record now for a conversation on another phone. Press
          Complete call when it ends.
        </p>
      )}
    </div>
  )
}
