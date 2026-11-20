import { lineToneKey, type LineTone } from '../../format/tone'

import type { TranscriptTurnViewModel } from './types/view-models'

// Who spoke a line, as the transcript lays it out: the customer on the left,
// the ICR on the right, and a line nobody could attribute in the middle, so
// the screen never claims a speaker it does not know.
export type SpeakerKind = 'customer' | 'icr' | 'unknown'

export const SPEAKER_LABELS: Record<SpeakerKind, string> = {
  customer: 'Customer',
  icr: 'ICR',
  unknown: 'Speaker not identified',
}

export function speakerKind(role: string): SpeakerKind {
  const normalized = role.toUpperCase()
  if (normalized.includes('ICR')) return 'icr'
  if (normalized.includes('CUSTOMER')) return 'customer'
  return 'unknown'
}

// Tones that make a customer's line worth a second look.
const KEY_TONES: ReadonlySet<LineTone> = new Set(['negative', 'frustrated', 'escalating'])

// A key moment: the customer (or a speaker who may be the customer) raises
// a complaint or sounds unhappy. The ICR's own lines never are; repeating a
// complaint back is not a new one.
export function isKeyMoment(turn: TranscriptTurnViewModel): boolean {
  if (speakerKind(turn.speakerRole) === 'icr') return false
  const tone = lineToneKey(turn.sentiment)
  return turn.complaintCategories.length > 0 || (tone !== null && KEY_TONES.has(tone))
}
