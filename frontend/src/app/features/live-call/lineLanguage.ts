// Language of a transcript line, for the `lang` attribute (so a screen
// reader picks the right voice) and for the spoken name of its chip.

const LANGUAGE_NAMES: Record<string, string> = {
  en: 'English',
  hi: 'Hindi',
  kn: 'Kannada',
  ml: 'Malayalam',
  ta: 'Tamil',
  te: 'Telugu',
}

// "ta-IN" / "TA" -> "ta"; null when it is not a language this app knows.
function normalize(code: string): string | null {
  const base = code.trim().toLowerCase().split(/[-_]/)[0]
  return base in LANGUAGE_NAMES ? base : null
}

// Each Indian language's own script, to tell whether a line is really
// written in it: a line tagged "en · ta" is often plain English text.
const SCRIPTS: Record<string, RegExp> = {
  hi: /[ऀ-ॿ]/,
  ta: /[஀-௿]/,
  te: /[ఀ-౿]/,
  kn: /[ಀ-೿]/,
  ml: /[ഀ-ൿ]/,
}

// The language the line is written in, so a screen reader picks the right
// voice. A code-mixed line counts as its non-English language when its text
// has that language's script (of two, the first listed that does). Without
// the script, English when it is listed. Undefined when unknown, so the text
// keeps the page's own language.
export function lineLang(languages: readonly string[], text?: string): string | undefined {
  const known = languages.map(normalize).filter((code): code is string => code !== null)
  const others = known.filter((code) => code !== 'en')
  if (text === undefined) return others[0] ?? known[0]
  const written = others.find((code) => SCRIPTS[code]?.test(text))
  if (written) return written
  if (known.includes('en')) return 'en'
  return others[0]
}

// "Tamil and English" for the chip that shows "ta · en".
export function spokenLanguageNames(languages: readonly string[]): string {
  const names = languages.map((code) => {
    const known = normalize(code)
    return known ? LANGUAGE_NAMES[known] : code
  })
  if (names.length <= 1) return names.join('')
  return `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`
}

// What the hidden announcer says when lines arrive during a call.

export type AnnounceableLine = {
  id: string
  speaker: string
  text: string
  lang: string | undefined
}

export type Announcement = {
  // Lines to read out, oldest first; empty when nothing new.
  lines: { text: string; lang: string | undefined }[]
  // Said instead of the lines when too many arrive at once.
  summary: string | null
  // Every line id ever handled, for the next call.
  handled: Set<string>
}

// More new lines than this at once (a catch-up after a reconnect) are
// summed up as "N new lines" instead of read one by one.
export const MAX_LINES_READ_AT_ONCE = 2

// `handled` null: the panel has just opened. The lines already there are
// the starting point and are not read. A line is read at most once, even if
// it later leaves the view and comes back.
export function planAnnouncement(
  handled: ReadonlySet<string> | null,
  lines: readonly AnnounceableLine[],
): Announcement {
  if (handled === null) {
    return { lines: [], summary: null, handled: new Set(lines.map((line) => line.id)) }
  }
  const fresh = lines.filter((line) => !handled.has(line.id) && line.text.trim() !== '')
  if (fresh.length === 0) {
    return { lines: [], summary: null, handled: new Set(handled) }
  }
  const next = new Set(handled)
  for (const line of fresh) next.add(line.id)
  if (fresh.length > MAX_LINES_READ_AT_ONCE) {
    return { lines: [], summary: `${fresh.length} new lines`, handled: next }
  }
  return {
    lines: fresh.map((line) => ({ text: `${line.speaker}: ${line.text}`, lang: line.lang })),
    summary: null,
    handled: next,
  }
}
