// Finding the transcript line a post-call complaint came from. Complaints
// carry no line id, but they usually quote the customer ("evidence"), and
// each line lists the complaint categories it raises.

export type FindableLine = {
  id: string
  text: string
  categories: readonly string[]
}

// Shorter quotes ("AC", "yes") would match lines by accident.
const MIN_QUOTE_LENGTH = 8

// Lower case, letters, digits and combining marks (Indic vowel signs) only,
// single spaces: quotes and lines differ in punctuation, "…" and spacing.
function normalize(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\p{M}\s]/gu, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

// The parts of a quote worth looking for: the whole of it, then the pieces
// between "…" when it was shortened.
function quoteParts(evidence: string): string[] {
  const parts = [evidence, ...evidence.split(/\.{3}|…/)]
  return parts
    .map(normalize)
    .filter((part, index, all) => part.length >= MIN_QUOTE_LENGTH && all.indexOf(part) === index)
}

// The id of the line a complaint was raised on, or null when none can be
// told: first the line holding the customer's quoted words, else the
// earliest line tagged with the complaint's category.
export function findComplaintLine(
  lines: readonly FindableLine[],
  category: string,
  evidence: string | null | undefined,
): string | null {
  const parts = evidence ? quoteParts(evidence) : []
  if (parts.length > 0) {
    const normalized = lines.map((line) => normalize(line.text))
    for (const part of parts) {
      const index = normalized.findIndex((text) => text.includes(part))
      if (index !== -1) return lines[index].id
    }
  }
  const wanted = category.trim().toLowerCase()
  const tagged = lines.find((line) =>
    line.categories.some((item) => item.trim().toLowerCase() === wanted),
  )
  return tagged?.id ?? null
}
