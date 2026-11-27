import { memo, useEffect, useImperativeHandle, useMemo, useRef, useState, type Ref } from 'react'

import { humanizeLabel } from '../../../format/text'
import { formatElapsedSeconds } from '../../../format/time'
import { lineToneKey } from '../../../format/tone'
import { formatAiStatus } from '../adapters/toViewModel'
import { isUnclearAudio, unclearAudioHint } from '../audioClarity'
import { voiceCueHint, voiceCueLabel, voiceCueOf } from '../voiceCue'
import { useTranscriptFollow } from '../hooks/useTranscriptFollow'
import {
  LIVE_ORDER_LABELS,
  liveRows,
  storeLiveOrder,
  storedLiveOrder,
  type LiveOrder,
} from '../liveOrder'
import {
  lineLang,
  planAnnouncement,
  spokenLanguageNames,
  type Announcement,
} from '../lineLanguage'
import { SPEAKER_LABELS, isKeyMoment, speakerKind } from '../transcriptLines'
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
  // Live mode, while the call is on: what is happening where the next
  // line will appear. null once the call has ended.
  liveActivity?: LiveActivity | null
  // Scroll to this line and flash it. A new `nonce` repeats the jump, so
  // asking for the same line twice still works.
  focusRequest?: LineFocusRequest | null
  // For keyboard shortcuts: jump to the newest line.
  controlRef?: Ref<TranscriptControl>
}

export type TranscriptControl = {
  jumpToLatest: () => void
}

export type LineFocusRequest = {
  utteranceId: string
  nonce: number
}

// How long a line jumped to stays ringed.
const FLASH_MS = 2000

// Ring the line, fading out (or held, then removed, with reduced motion).
// Done with the Web Animations API rather than a class, so a re-render of
// the line cannot cut it short and a second jump restarts it.
function flashLine(element: HTMLElement, reducedMotion: boolean) {
  const accent =
    getComputedStyle(element).getPropertyValue('--color-accent').trim() || '#1d6fd8'
  const ring = `0 0 0 3px ${accent}`
  element.getAnimations().forEach((animation) => {
    if (animation.id === 'jump-flash') animation.cancel()
  })
  const animation = element.animate(
    reducedMotion
      ? [{ boxShadow: ring }, { boxShadow: ring }]
      : [{ boxShadow: ring }, { boxShadow: ring, offset: 0.4 }, { boxShadow: '0 0 0 3px transparent' }],
    { duration: FLASH_MS, easing: 'ease-out' },
  )
  animation.id = 'jump-flash'
}

export type LiveActivity = {
  onHold: boolean
  // What the AI is doing now ("transcribing", ...); null: just listening.
  aiStatus: string | null
}

function LiveActivitySlot({ activity }: { activity: LiveActivity }) {
  if (activity.onHold) {
    return (
      <div className="live-call__activity live-call__activity--hold">
        On hold: nothing is transcribed until the call is resumed.
      </div>
    )
  }
  return (
    <div className="live-call__activity">
      <span className="live-call__activity-dot" aria-hidden="true" />
      {activity.aiStatus && activity.aiStatus !== 'listening'
        ? `${formatAiStatus(activity.aiStatus)}…`
        : 'Listening…'}
    </div>
  )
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
  const kind = speakerKind(turn.speakerRole)
  // How the customer sounded; the executive's own voice is not shown.
  const voiceCue = kind === 'icr' ? null : voiceCueOf(turn.voiceTone)
  // Each cue has one job: position and label say who spoke, the amber
  // edge says it matters, and the tone is a small dot with its name.
  const className = [
    'live-call__turn',
    `live-call__turn--${kind}`,
    isKeyMoment(turn) ? 'live-call__turn--key' : '',
    isLatest ? 'live-call__turn--latest' : '',
    isNew ? 'live-call__turn--new' : '',
  ]
    .filter(Boolean)
    .join(' ')

  return (
    // tabIndex -1: focusable by a jump to the line, never in the Tab order.
    <article className={className} data-utterance-id={turn.utteranceId} tabIndex={-1}>
      <div className="live-call__turn-meta">
        <span className="live-call__speaker">
          {SPEAKER_LABELS[kind]}
        </span>

        {/* Hidden from screen readers: the newest line is first anyway, and
            a tag hopping from line to line would only be noise. */}
        {isLatest && (
          <span className="live-call__latest-tag" aria-hidden="true">Latest</span>
        )}

        {turn.languages.length >
          0 && (
          <span className="live-call__language">
            <span aria-hidden="true">
              {turn.languages.join(
                ' · ',
              )}
            </span>
            <span className="visually-hidden">
              {spokenLanguageNames(turn.languages)}
            </span>
          </span>
        )}

        {/* Faint on purpose: a caution about the words, not an alarm. */}
        {turn.confidence !== null && isUnclearAudio(turn.confidence) && (
          <span
            className="live-call__unclear-tag"
            title={unclearAudioHint(turn.confidence)}
          >
            Unclear audio
          </span>
        )}

        <span className="live-call__timestamp">
          {formatElapsedSeconds(
            turn.startTime,
          )}
        </span>

        {voiceCue && turn.voiceTone && (
          <span
            className={`live-call__voice-tag live-call__voice-tag--${voiceCue}`}
            title={voiceCueHint(turn.voiceTone, turn.sentimentVoiceAdjusted) || undefined}
          >
            <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true" focusable="false">
              <path
                d="M3 6v4M6 4v8M9 2v12M12 5v6"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                fill="none"
              />
            </svg>
            {voiceCueLabel(voiceCue)}
          </span>
        )}

        {tone && (
          <span className="live-call__turn-tone">
            <span className={`tone-dot tone-dot--${tone}`} aria-hidden="true" />
            {humanizeLabel(tone)}
            {turn.sentimentVoiceAdjusted && (
              <span className="visually-hidden"> (moved from Neutral by the voice)</span>
            )}
          </span>
        )}
      </div>

      <p lang={lineLang(turn.languages, turn.transcript)}>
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

type AnnouncerState = {
  // The transcript last looked at, so a re-render with the same one does nothing.
  transcript: TranscriptTurnViewModel[]
  handled: Set<string>
  message: Announcement | null
  // Bumped per message, so the same words said twice are still announced.
  count: number
}

// Live mode: reads each line that arrives during the call to a screen
// reader exactly once, in its own language. The visible list stays quiet
// (aria-live off), so its "Latest" tag, filter and "show earlier" changes
// are never read out, and nothing is read twice.
function LineAnnouncer({
  transcript,
  active,
}: {
  // The whole call, oldest first: the filter never affects what is read.
  transcript: TranscriptTurnViewModel[]
  // Only while the call is on.
  active: boolean
}) {
  // Lines already there when the panel opened are the starting point.
  const [state, setState] = useState<AnnouncerState>(() => ({
    transcript,
    handled: new Set(transcript.map((turn) => turn.utteranceId)),
    message: null,
    count: 0,
  }))

  // Adjusting state during render: React's pattern for deriving it from props.
  if (state.transcript !== transcript) {
    const plan = planAnnouncement(
      state.handled,
      transcript.map((turn) => ({
        id: turn.utteranceId,
        speaker: SPEAKER_LABELS[speakerKind(turn.speakerRole)],
        text: turn.transcript,
        lang: lineLang(turn.languages, turn.transcript),
      })),
    )
    const speaks = active && (plan.summary !== null || plan.lines.length > 0)
    setState({
      transcript,
      handled: plan.handled,
      message: speaks ? plan : state.message,
      count: speaks ? state.count + 1 : state.count,
    })
  }

  const { message, count } = state
  return (
    <div className="visually-hidden" aria-live="polite">
      {message && (
        <div key={count}>
          {message.summary !== null ? (
            <p>{message.summary}</p>
          ) : (
            message.lines.map((line, index) => (
              <p key={index} lang={line.lang}>
                {line.text}
              </p>
            ))
          )}
        </div>
      )}
    </div>
  )
}

export function TranscriptPanel({
  transcript,
  mode = 'review',
  liveActivity = null,
  focusRequest = null,
  controlRef,
}: TranscriptPanelProps) {
  const isLive = mode === 'live'

  // Lines already there when the panel opened don't fade in; later ones do.
  const [initialIds, setInitialIds] = useState(
    () => new Set(transcript.map((turn) => turn.utteranceId)),
  )
  const [showAll, setShowAll] = useState(false)
  const [keyMomentsOnly, setKeyMomentsOnly] = useState(false)
  // Live only: newest line on top (default) or at the bottom, like a chat.
  const [order, setOrder] = useState<LiveOrder>(storedLiveOrder)
  const newestFirst = order === 'newest-first'
  // The line to scroll to and flash once it is on screen.
  const [jump, setJump] = useState<LineFocusRequest | null>(null)
  const [handledRequest, setHandledRequest] = useState<number | null>(null)

  const keyMoments = useMemo(() => transcript.filter(isKeyMoment), [transcript])

  const jumpTo = (utteranceId: string, nonce: number) => {
    // A line hidden by "Key moments only" is brought back first.
    if (keyMomentsOnly && !keyMoments.some((turn) => turn.utteranceId === utteranceId)) {
      setKeyMomentsOnly(false)
    }
    setShowAll(true)
    setJump({ utteranceId, nonce })
  }

  // A jump asked for from outside (a complaint in the summary). Adjusting
  // state during render: React's pattern for reacting to a prop.
  if (focusRequest && focusRequest.nonce !== handledRequest) {
    setHandledRequest(focusRequest.nonce)
    jumpTo(focusRequest.utteranceId, focusRequest.nonce)
  }
  const shown = keyMomentsOnly ? keyMoments : transcript
  const newestId = transcript.at(-1)?.utteranceId ?? null

  // Review: the whole call, oldest first. Live: the chosen order, the most
  // recent lines only until the reader asks for more.
  const { rows, hiddenCount } = useMemo(
    () =>
      isLive
        ? liveRows(shown, order, LIVE_VISIBLE_LINES, showAll)
        : { rows: shown, hiddenCount: 0 },
    [isLive, shown, order, showAll],
  )
  const newestRowIndex = newestFirst ? 0 : rows.length - 1

  const rowIds = useMemo(() => rows.map((turn) => turn.utteranceId), [rows])

  const listRef = useRef<HTMLDivElement | null>(null)
  const { onScroll, unseenCount, jumpToLatest } = useTranscriptFollow(listRef, rowIds, isLive, order)
  useImperativeHandle(controlRef, () => ({ jumpToLatest }), [jumpToLatest])

  // Once the line is rendered: scroll the page and the list to it, flash it,
  // and move focus there so a screen reader reads it.
  useEffect(() => {
    if (!jump) return
    const element = listRef.current?.querySelector<HTMLElement>(
      `[data-utterance-id="${CSS.escape(jump.utteranceId)}"]`,
    )
    if (!element) return
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    // Instant: from the summary the line can be thousands of pixels away,
    // and the flash already shows where the jump landed.
    element.scrollIntoView({ block: 'center', behavior: 'auto' })
    element.focus({ preventScroll: true })
    flashLine(element, reducedMotion)
  }, [jump])

  const toggleKeyMoments = (checked: boolean) => {
    setKeyMomentsOnly(checked)
    // Lines brought back by the switch are not new; don't fade them in.
    setInitialIds(new Set(transcript.map((turn) => turn.utteranceId)))
    jumpToLatest()
  }

  const changeOrder = (value: LiveOrder) => {
    setOrder(value)
    storeLiveOrder(value)
  }

  const showEarlierButton = hiddenCount > 0 && (
    <button
      type="button"
      className="button button--secondary live-call__show-earlier"
      onClick={() => setShowAll(true)}
    >
      {hiddenCount === 1
        ? 'Show 1 earlier line'
        : `Show ${hiddenCount} earlier lines`}
    </button>
  )
  const activitySlot = isLive && liveActivity && <LiveActivitySlot activity={liveActivity} />

  return (
    <section className="panel live-call__transcript-panel">
      {isLive && <LineAnnouncer transcript={transcript} active={liveActivity !== null} />}

      <div className="live-call__section-heading">
        <div>
          <p className="panel__label">
            {isLive
              ? `Live transcript · ${LIVE_ORDER_LABELS[order].toLowerCase()}`
              : 'Transcript'}
          </p>

          <h4>Conversation</h4>
        </div>

        <div className="live-call__transcript-tools">
          {isLive && (
            <fieldset className="live-call__order-switch">
              <legend>Order</legend>
              {(Object.keys(LIVE_ORDER_LABELS) as LiveOrder[]).map((value) => (
                <label key={value}>
                  <input
                    type="radio"
                    name="live-transcript-order"
                    value={value}
                    checked={order === value}
                    onChange={() => changeOrder(value)}
                  />
                  {LIVE_ORDER_LABELS[value]}
                </label>
              ))}
            </fieldset>
          )}

          {transcript.length > 0 && (
            <label className="live-call__key-filter">
              <input
                type="checkbox"
                checked={keyMomentsOnly}
                onChange={(event) => toggleKeyMoments(event.target.checked)}
              />
              Key moments only ({keyMoments.length})
            </label>
          )}

          <span className="live-call__count-badge">
            {keyMomentsOnly
              ? `${shown.length} of ${transcript.length} lines`
              : transcript.length === 1
                ? '1 line'
                : `${transcript.length} lines`}
          </span>
        </div>
      </div>

      {transcript.length === 0 ? (
        <div className="live-call__empty-state">
          {activitySlot}
          <strong>
            {isLive ? 'No lines yet' : 'No speech was recorded on this call'}
          </strong>

          {isLive && (
            <span>
              Lines appear here as people speak, newest {newestFirst ? 'on top' : 'at the bottom'}.
            </span>
          )}
        </div>
      ) : (
        <>
        {/* Live, the tone sits in the call header; the strip is for review. */}
        {!isLive && (
          <ToneTimeline
            transcript={transcript}
            onSelect={(utteranceId) => jumpTo(utteranceId, Date.now())}
          />
        )}
        <div className="live-call__transcript-frame">
          {unseenCount > 0 && (
            <button
              type="button"
              className={`live-call__new-lines${newestFirst ? '' : ' live-call__new-lines--below'}`}
              onClick={jumpToLatest}
            >
              <span aria-hidden="true">{newestFirst ? '↑' : '↓'}</span>{' '}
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
            // A log by meaning, but silent: LineAnnouncer reads new lines.
            {...(isLive
              ? { role: 'log', 'aria-live': 'off' as const, 'aria-label': 'Live transcript' }
              : {})}
          >
            {/* Where the next line will appear: the top, or the bottom. */}
            {newestFirst ? activitySlot : showEarlierButton}

            {rows.length === 0 && (
              <p className="live-call__compact-empty">
                No key moments yet: no complaint or unhappy tone from the customer.
              </p>
            )}

            {rows.map((turn, index) => (
              <TranscriptTurn
                key={turn.utteranceId}
                turn={turn}
                // With "Key moments only" on, the newest row is only
                // "Latest" if it really is the newest line of the call.
                isLatest={isLive && index === newestRowIndex && turn.utteranceId === newestId}
                isNew={isLive && !initialIds.has(turn.utteranceId)}
              />
            ))}

            {newestFirst ? showEarlierButton : activitySlot}
          </div>
        </div>
        </>
      )}
    </section>
  )
}
