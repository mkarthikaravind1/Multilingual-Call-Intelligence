import { humanizeLabel } from '../../../format/text'
import { formatElapsedSeconds } from '../../../format/time'
import { LINE_TONES, lineToneKey } from '../../../format/tone'

import type { TranscriptTurnViewModel } from '../types/view-models'

type ToneTimelineProps = {
  transcript: TranscriptTurnViewModel[]
  // When given, each bar is a button that shows its line in the transcript.
  onSelect?: (utteranceId: string) => void
}

// How the customer's tone moved over the call: one bar per rated line, in
// order. Height and colour both follow the tone, so it reads without colour.
export function ToneTimeline({ transcript, onSelect }: ToneTimelineProps) {
  const rated = transcript.filter((turn) => lineToneKey(turn.sentiment) !== null)
  if (rated.length === 0) {
    return null
  }

  return (
    <div className="tone-timeline">
      <div className="tone-timeline__heading">
        <span className="panel__label">
          Customer tone over the call
          {onSelect && <span className="tone-timeline__hint"> · click a bar to see the line</span>}
        </span>
        <ul className="tone-timeline__legend" aria-hidden="true">
          {LINE_TONES.map((tone) => (
            <li key={tone}>
              <span className={`tone-dot tone-dot--${tone}`} />
              {humanizeLabel(tone)}
            </li>
          ))}
        </ul>
      </div>
      <ol className="tone-timeline__bars">
        {rated.map((turn) => {
          const tone = lineToneKey(turn.sentiment)!
          const label = `${formatElapsedSeconds(turn.startTime)} · ${humanizeLabel(tone)}`
          if (!onSelect) {
            return (
              <li
                key={turn.utteranceId}
                className={`tone-timeline__bar tone-timeline__bar--${tone}`}
                title={`${label}: ${turn.transcript}`}
              >
                <span className="visually-hidden">{label}</span>
              </li>
            )
          }
          // The whole column is the button, so even a short bar is easy to hit.
          return (
            <li key={turn.utteranceId} className="tone-timeline__slot">
              <button
                type="button"
                className="tone-timeline__hit"
                title={`${label}: ${turn.transcript}`}
                aria-label={`${label}: show this line`}
                onClick={() => onSelect(turn.utteranceId)}
              >
                <span className={`tone-timeline__bar tone-timeline__bar--${tone}`} />
              </button>
            </li>
          )
        })}
      </ol>
    </div>
  )
}
