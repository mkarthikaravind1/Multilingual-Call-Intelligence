import type { TranscriptTurnViewModel } from './types/view-models'

// Spoken order: when the line started, then its id (the server's own order,
// so two lines starting at the same moment never swap places).
export function compareTurns(
  a: TranscriptTurnViewModel,
  b: TranscriptTurnViewModel,
): number {
  if (a.startTime !== b.startTime) {
    return a.startTime - b.startTime
  }
  if (a.utteranceId === b.utteranceId) {
    return 0
  }
  return a.utteranceId < b.utteranceId ? -1 : 1
}

function sameStrings(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((value, index) => value === b[index])
}

function sameTurn(a: TranscriptTurnViewModel, b: TranscriptTurnViewModel): boolean {
  return (
    a.utteranceId === b.utteranceId &&
    a.transcript === b.transcript &&
    a.speakerRole === b.speakerRole &&
    a.startTime === b.startTime &&
    a.endTime === b.endTime &&
    a.confidence === b.confidence &&
    a.sentiment === b.sentiment &&
    a.multiCategory === b.multiCategory &&
    sameStrings(a.languages, b.languages) &&
    sameStrings(a.complaintCategories, b.complaintCategories)
  )
}

// The server's snapshot is the whole transcript, so it decides which lines
// exist; a line it re-transcribed or re-labelled replaces the old copy. Lines
// that did not change keep their old object, and an unchanged transcript
// returns `previous` itself, so nothing re-renders without a reason.
export function reconcileTranscript(
  previous: TranscriptTurnViewModel[],
  incoming: TranscriptTurnViewModel[],
): TranscriptTurnViewModel[] {
  const previousById = new Map(previous.map((turn) => [turn.utteranceId, turn]))

  const byId = new Map<string, TranscriptTurnViewModel>()
  for (const turn of incoming) {
    const old = previousById.get(turn.utteranceId)
    byId.set(turn.utteranceId, old && sameTurn(old, turn) ? old : turn)
  }

  const next = [...byId.values()].sort(compareTurns)

  const unchanged =
    next.length === previous.length && next.every((turn, index) => turn === previous[index])

  return unchanged ? previous : next
}
