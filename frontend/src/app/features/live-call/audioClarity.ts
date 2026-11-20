// "Unclear audio": a line the speech-to-text was unsure of, so its words
// may be wrong. Same threshold as the backend's poor-audio alert
// (ALERT_POOR_AUDIO_CONFIDENCE_BELOW), so the line and the alert agree.
//
// Sarvam reports no transcription confidence, so today every line's
// confidence is null and the tag never shows; it starts working once the
// speech-to-text fills in a 0-1 score per line.
export const UNCLEAR_AUDIO_BELOW = 0.6

export function isUnclearAudio(confidence: number | null | undefined): boolean {
  return (
    typeof confidence === 'number' &&
    Number.isFinite(confidence) &&
    confidence < UNCLEAR_AUDIO_BELOW
  )
}

// Tooltip for the tag: "Transcribed with 42% confidence: the words may be wrong."
export function unclearAudioHint(confidence: number): string {
  return `Transcribed with ${Math.round(confidence * 100)}% confidence: the words may be wrong.`
}
