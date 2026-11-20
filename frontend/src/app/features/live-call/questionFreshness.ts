// Which suggested questions the executive has not been shown before.
// Questions are matched by their text, the same key the accept/skip
// choices use; a question that only moved up or down is not new.

export type QuestionFreshness = {
  // The questions in `shown` that were not in `seen`, in list order.
  fresh: string[]
  // `seen` plus everything in `shown`.
  seen: Set<string>
}

export function findFreshQuestions(
  seen: ReadonlySet<string> | null,
  shown: readonly string[],
): QuestionFreshness {
  // The first list on screen is the starting point: nothing in it is new.
  if (seen === null) {
    return { fresh: [], seen: new Set(shown) }
  }
  const fresh = shown.filter((question, index) =>
    !seen.has(question) && shown.indexOf(question) === index,
  )
  if (fresh.length === 0) {
    return { fresh, seen: new Set(seen) }
  }
  return { fresh, seen: new Set([...seen, ...fresh]) }
}
