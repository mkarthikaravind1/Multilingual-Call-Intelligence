import { memo, useMemo, useRef, useState } from 'react'

import { humanizeLabel } from '../../../format/text'
import { formatElapsedSeconds } from '../../../format/time'
import { lineToneKey } from '../../../format/tone'
import { useTranscriptFollow } from '../hooks/useTranscriptFollow'
import { ToneTimeline } from './ToneTimeline'

import type {
  TranscriptTurnViewModel,
} from '../types/view-models'

// 'live': newest line on top, the latest line marked, new lines fade in, and
// only the most recent lines are shown until the reader asks for more.
// 'review': the whole call, oldest line first, read like a document.
export type TranscriptMode = 'live' | 'review'

// Lines shown in live mode before "Show earlier lines".
export const LIVE_VISIBLE_LINES = 100

type TranscriptPanelProps = {
  // In spoken order, oldest first.
  transcript: TranscriptTurnViewModel[]
  mode?: TranscriptMode
}

function roleLabel(role: string) {
  const normalized =
    role.toUpperCase()

  if (normalized.includes('ICR')) {
    return 'ICR'
  }

  if (
    normalized.includes(
      'CUSTOMER',
    )
  ) {
    return 'Customer'
  }

  return role || 'Unknown speaker'
}

type TranscriptTurnProps = {
  turn: TranscriptTurnViewModel
  isLatest: boolean
  // Arrived while the panel was open: fades in once, when it first appears.
  isNew: boolean
}

// Memoised: a line re-renders only when it changes or stops being the latest.
const TranscriptTurn = memo(function TranscriptTurn({
  turn,
  isLatest,
  isNew,
}: TranscriptTurnProps) {
  const tone = lineToneKey(turn.sentiment)
  const speaker = roleLabel(turn.speakerRole)
  const className = [
    'live-call__turn',
    `live-call__turn--${speaker.toLowerCase()}`,
    tone ? `live-call__turn--tone-${tone}` : '',
    isLatest ? 'live-call__turn--latest' : '',
    isNew ? 'live-call__turn--new' : '',
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <article className={className} data-utterance-id={turn.utteranceId}>
      <div className="live-call__turn-meta">
        <span className="live-call__speaker">
          {speaker}
        </span>

        {isLatest && (
          <span className="live-call__latest-tag">Latest</span>
        )}

        {turn.languages.length >
          0 && (
          <span className="live-call__language">
            {turn.languages.join(
              ' · ',
            )}
          </span>
        )}

        <span className="live-call__timestamp">
          {formatElapsedSeconds(
            turn.startTime,
          )}
        </span>

        {tone && (
          <span className="live-call__turn-tone">
            <span className={`tone-dot tone-dot--${tone}`} aria-hidden="true" />
            {humanizeLabel(tone)}
          </span>
        )}
      </div>

      <p>
        {turn.transcript}
      </p>

      {turn.complaintCategories.length > 0 && (
        <div className="live-call__turn-categories">
          {turn.complaintCategories.map((category) => (
            <span className="live-call__turn-category" key={category}>
              {category}
            </span>
          ))}
          {turn.multiCategory && (
            <span
              className="live-call__turn-multi"
              title="This line covers more than one complaint"
            >
              Several issues
            </span>
          )}
        </div>
      )}
    </article>
  )
})

export function TranscriptPanel({
  transcript,
  mode = 'review',
}: TranscriptPanelProps) {
  const isLive = mode === 'live'

  // Lines already there when the panel opened don't fade in; later ones do.
  const [initialIds] = useState(
    () => new Set(transcript.map((turn) => turn.utteranceId)),
  )
  const [showAll, setShowAll] = useState(false)

  const ordered = useMemo(
    () => (isLive ? [...transcript].reverse() : transcript),
    [isLive, transcript],
  )

  const hiddenCount =
    isLive && !showAll ? Math.max(0, ordered.length - LIVE_VISIBLE_LINES) : 0

  const rows = useMemo(
    () => (hiddenCount > 0 ? ordered.slice(0, LIVE_VISIBLE_LINES) : ordered),
    [ordered, hiddenCount],
  )

  const rowIds = useMemo(() => rows.map((turn) => turn.utteranceId), [rows])

  const listRef = useRef<HTMLDivElement | null>(null)
  const { onScroll, unseenCount, jumpToLatest } = useTranscriptFollow(listRef, rowIds, isLive)

  return (
    <section className="panel live-call__transcript-panel">
      <div className="live-call__section-heading">
        <div>
          <p className="panel__label">
            {isLive ? 'Live transcript · newest first' : 'Transcript'}
          </p>

          <h4>Conversation</h4>
        </div>

        <span className="live-call__count-badge">
          {transcript.length} turns
        </span>
      </div>

      {transcript.length === 0 ? (
        <div className="live-call__empty-state">
          <strong>
            No transcript turns yet
          </strong>

          <span>
            Finalized utterances received
            by the backend will appear
            here.
          </span>
        </div>
      ) : (
        <>
        <ToneTimeline transcript={transcript} />
        <div className="live-call__transcript-frame">
          {unseenCount > 0 && (
            <button
              type="button"
              className="live-call__new-lines"
              onClick={jumpToLatest}
            >
              <span aria-hidden="true">↑</span>{' '}
              {unseenCount === 1
                ? '1 new line'
                : `${unseenCount} new lines`}
            </button>
          )}
          <div
            className={`live-call__transcript-list${
              isLive ? ' live-call__transcript-list--live' : ''
            }`}
            ref={listRef}
            onScroll={onScroll}
          >
            {rows.map((turn, index) => (
              <TranscriptTurn
                key={turn.utteranceId}
                turn={turn}
                isLatest={isLive && index === 0}
                isNew={isLive && !initialIds.has(turn.utteranceId)}
              />
            ))}

            {hiddenCount > 0 && (
              <button
                type="button"
                className="button button--secondary live-call__show-earlier"
                onClick={() => setShowAll(true)}
              >
                {hiddenCount === 1
                  ? 'Show 1 earlier line'
                  : `Show ${hiddenCount} earlier lines`}
              </button>
            )}
          </div>
        </div>
        </>
      )}
    </section>
  )
}
