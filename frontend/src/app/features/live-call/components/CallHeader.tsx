import { useEffect, useState, type ReactNode } from 'react'

import { humanizeLabel } from '../../../format/text'
import { formatCallDuration, formatElapsedSeconds } from '../../../format/time'
import { lineToneKey } from '../../../format/tone'

import type {
  CallMetadataViewModel,
  SentimentViewModel,
} from '../types/view-models'

import type {
  LiveSocketStatus,
} from '../services/liveCallSocket'

import {
  formatCallDirection,
  formatCallPhase,
  formatLoggingStatus,
} from '../adapters/toViewModel'
import { useCallDirectory } from '../hooks/useCallDirectory'
import { ConnectionStatus } from './ConnectionStatus'

type CallHeaderProps = {
  call: CallMetadataViewModel | null
  connectionStatus: LiveSocketStatus
  isLoading: boolean
  isCompleting: boolean
  isStarting: boolean
  // True while showing a call started from this page (not one opened
  // from a call list), so it can be completed before starting another.
  isLiveSession: boolean
  onStartCall: () => void
  onCompleteCall: () => void
  // Put the call on hold (true) or take it off hold.
  onSetHold?: (onHold: boolean) => void
  isChangingHold?: boolean
  // Where the call's record stands; shown once the call is over. (What the
  // AI is doing now is shown in the transcript, where the next line lands.)
  loggingStatuses?: string[]
  // Who the call is with, when known (from the call's customer record).
  customer?: CallCustomerLabel | null
  // The customer's tone so far; one chip in the header.
  sentiment?: SentimentViewModel | null
  // Extra controls shown in the same box (e.g. test audio).
  children?: ReactNode
}

export type CallCustomerLabel = {
  name: string | null
  number: string | null
  vehicle: string | null
}

// Time on the call, ticking each second while it is live.
function CallTimer({ startTime, endTime }: { startTime: number; endTime: number | null }) {
  const [now, setNow] = useState(() => Date.now() / 1000)

  useEffect(() => {
    if (endTime != null) return
    const id = window.setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => window.clearInterval(id)
  }, [endTime])

  const text =
    endTime != null
      ? formatCallDuration(startTime, endTime)
      : formatElapsedSeconds(Math.max(0, now - startTime))
  return (
    <span className="live-call__timer" title="Time on the call">
      {text}
    </span>
  )
}

export function CallHeader({
  call,
  connectionStatus,
  isLoading,
  isCompleting,
  isStarting,
  isLiveSession,
  onStartCall,
  onCompleteCall,
  onSetHold,
  isChangingHold = false,
  loggingStatuses = [],
  customer = null,
  sentiment = null,
  children,
}: CallHeaderProps) {
  const isActive = call?.status.toLowerCase() === 'active'
  const isOnHold = call?.phase === 'on_hold'
  const directory = useCallDirectory()
  const nameOf = (entries: typeof directory.locations, id: string | null) =>
    entries.find((entry) => entry.id === id)?.name ?? null
  // "Incoming · Chennai · Asha", or as much of it as was recorded.
  const takenBy = call
    ? [
        formatCallDirection(call.direction),
        call.locationName ?? nameOf(directory.locations, call.locationId),
        call.executiveName ?? nameOf(directory.executives, call.executiveUserId),
      ]
        .filter(Boolean)
        .join(' · ')
    : ''

  const canComplete =
    Boolean(call) &&
    isActive &&
    !isLoading &&
    !isCompleting

  // A call in progress on this page is completed first; otherwise
  // (no call, a finished one, or one opened from a list) a new one can start.
  const canStartNew = !(isLiveSession && isActive)

  return (
    <section className="live-call__header panel">
      <div className="live-call__call-selector">
        {canStartNew && (
          <button
            type="button"
            onClick={onStartCall}
            disabled={isStarting || isLoading}
          >
            {isStarting
              ? 'Starting…'
              : 'Start new call'}
          </button>
        )}

        {canComplete && (
          <button
            type="button"
            className={canStartNew ? 'live-call__secondary-button' : undefined}
            onClick={onCompleteCall}
            disabled={isCompleting}
          >
            {isCompleting
              ? 'Completing…'
              : 'Complete call'}
          </button>
        )}

        {call && isActive && onSetHold && (
          <button
            type="button"
            className="live-call__secondary-button"
            onClick={() => onSetHold(!isOnHold)}
            disabled={isChangingHold || isCompleting}
            aria-pressed={isOnHold}
            title={
              isOnHold
                ? 'Take the customer off hold'
                : 'While on hold, nothing is transcribed or analysed'
            }
          >
            {isOnHold ? 'Resume call' : 'Hold'}
          </button>
        )}

        {call && (
          <div className="live-call__identity">
            <strong className="live-call__customer">
              {customer?.name ?? customer?.number ?? call.customerName ?? call.callerNumber ??
                'Customer not identified yet'}
            </strong>
            {(customer?.vehicle ?? call.vehicleRegistration) && (
              <span className="post-call__vehicle">
                {customer?.vehicle ?? call.vehicleRegistration}
              </span>
            )}
            {takenBy && <span className="live-call__taken-by">{takenBy}</span>}
          </div>
        )}

        <div className="live-call__header-status">
          {call && (
            <span
              className={`live-call__call-status live-call__call-status--${
                call.phase ?? call.status.toLowerCase()
              }`}
              title="Call status"
            >
              {formatCallPhase(call.phase, call.status)}
              <span aria-hidden="true"> · </span>
              <CallTimer startTime={call.startTime} endTime={call.endTime} />
            </span>
          )}
          {sentiment && (
            <span
              className="live-call__tone-chip"
              title={`${Math.round(sentiment.confidence * 100)}% sure${
                sentiment.evidence ? `: ${sentiment.evidence}` : ''
              }`}
            >
              Customer tone
              <span
                className={`tone-dot tone-dot--${lineToneKey(sentiment.label) ?? 'neutral'}`}
                aria-hidden="true"
              />
              <strong>{humanizeLabel(sentiment.label)}</strong>
            </span>
          )}
          {/* Record-keeping chips matter once the call is over, not during it. */}
          {!isActive &&
            loggingStatuses.map((status) => (
              <span
                key={status}
                className={`live-call__logging-status live-call__logging-status--${status}`}
                title="Call record"
              >
                {formatLoggingStatus(status)}
              </span>
            ))}
          {/* The connection is only worth a chip when something is wrong. */}
          {isActive && connectionStatus !== 'connected' && (
            <ConnectionStatus status={connectionStatus} />
          )}
        </div>
      </div>
      {children}
    </section>
  )
}
