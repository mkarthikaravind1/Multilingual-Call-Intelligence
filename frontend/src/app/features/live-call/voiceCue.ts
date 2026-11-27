// How a customer's line sounded, from the backend's voice measurement
// (VOICE_TONE_ENABLED): pitch, loudness and speaking rate against the same
// speaker earlier in the call. Shown as a small label beside the line; the
// numbers are in its tooltip.
import type { VoiceToneDto } from './types/dto'

export type VoiceCue = 'calm' | 'raised' | 'agitated'

const LABELS: Record<VoiceCue, string> = {
  calm: 'Calm voice',
  raised: 'Raised voice',
  agitated: 'Agitated voice',
}

export function voiceCueOf(tone: VoiceToneDto | null | undefined): VoiceCue | null {
  const cue = tone?.cue
  return cue === 'calm' || cue === 'raised' || cue === 'agitated' ? cue : null
}

export function voiceCueLabel(cue: VoiceCue): string {
  return LABELS[cue]
}

function signed(value: number, digits: number): string {
  const text = value.toFixed(digits)
  return value > 0 ? `+${text}` : text
}

// "Pitch +3.1 semitones, loudness +6 dB, pace 1.3× the usual (3.2 words/s)."
// plus, when it happened, that the voice moved the line's tone.
export function voiceCueHint(tone: VoiceToneDto, voiceAdjusted: boolean): string {
  const parts: string[] = []
  if (typeof tone.pitch_change_semitones === 'number') {
    parts.push(`pitch ${signed(tone.pitch_change_semitones, 1)} semitones`)
  }
  if (typeof tone.loudness_change_db === 'number') {
    parts.push(`loudness ${signed(tone.loudness_change_db, 0)} dB`)
  }
  if (typeof tone.rate_ratio === 'number') {
    const rate =
      typeof tone.speaking_rate === 'number' ? ` (${tone.speaking_rate.toFixed(1)} words/s)` : ''
    parts.push(`pace ${tone.rate_ratio.toFixed(1)}× the usual${rate}`)
  }
  const numbers = parts.length > 0 ? `Against this caller's usual voice: ${parts.join(', ')}.` : ''
  const adjusted = voiceAdjusted ? ' The voice moved this line’s tone from Neutral to Negative.' : ''
  return `${numbers}${adjusted}`.trim()
}
