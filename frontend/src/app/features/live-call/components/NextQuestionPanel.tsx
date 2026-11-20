import { useEffect, useImperativeHandle, useState, type Ref } from 'react'

import { findFreshQuestions } from '../questionFreshness'
import { callRestService } from '../services/callRestService'
import type { QuestionOutcomeChoice } from '../types/dto'
import type {
  QuestionSuggestionViewModel,
} from '../types/view-models'

// How long a question just shown for the first time stays marked "New".
const FRESH_MARK_MS = 6000

type NextQuestionPanelProps = {
  // The suggested questions, the most relevant first.
  suggestions: QuestionSuggestionViewModel[]
  emptyMessage?: string
  // With the call's id, the executive can accept or skip each question
  // while the call is live.
  callId?: string
  isCallActive?: boolean
  // Whether the call's analysis has loaded. The first loaded list is the
  // starting point, so opening a call midway marks nothing as new.
  isReady?: boolean
  // For keyboard shortcuts: accept or skip the question shown first.
  controlRef?: Ref<NextQuestionControl>
}

export type NextQuestionControl = {
  chooseTop: (outcome: QuestionOutcomeChoice) => void
}

type FreshTracking = {
  callId: string | undefined
  // The list last compared, so a re-render with the same list does nothing.
  shownKey: string | null
  seen: Set<string> | null
  fresh: string[]
  // Bumped each time new questions are marked, to restart the timer.
  stamp: number
}

export function NextQuestionPanel({
  suggestions,
  emptyMessage = 'No question to suggest yet.',
  callId,
  isCallActive = false,
  isReady = true,
  controlRef,
}: NextQuestionPanelProps) {
  // What was chosen for each question of this call, by its text.
  const [outcomes, setOutcomes] = useState<Record<string, QuestionOutcomeChoice>>({})
  // The question whose choice is being saved.
  const [saving, setSaving] = useState<string | null>(null)
  const [saveError, setSaveError] = useState<string | null>(null)
  // While the pointer or keyboard is in the panel, the list holds still:
  // a re-ranking must never move a question out from under a click.
  const [held, setHeld] = useState<QuestionSuggestionViewModel[] | null>(null)
  const [showMore, setShowMore] = useState(false)

  const [tracking, setTracking] = useState<FreshTracking>({
    callId,
    shownKey: null,
    seen: null,
    fresh: [],
    stamp: 0,
  })

  const listed = held ?? suggestions
  const visible = showMore ? listed : listed.slice(0, 1)
  const moreCount = listed.length - 1

  // Compare what is on screen now with what was shown before. While the
  // list is held it does not change, so a question is only marked new once
  // it can actually be seen. (Adjusting state during render is React's
  // pattern for deriving state from props.)
  const shownTexts = listed.map((suggestion) => suggestion.question)
  const shownKey = shownTexts.join('\n')
  if (tracking.callId !== callId) {
    setTracking({ callId, shownKey: null, seen: null, fresh: [], stamp: 0 })
  } else if (isReady && shownKey !== tracking.shownKey) {
    const { fresh, seen } = findFreshQuestions(tracking.seen, shownTexts)
    setTracking({
      callId,
      shownKey,
      seen,
      fresh: fresh.length > 0 ? fresh : tracking.fresh,
      stamp: fresh.length > 0 ? tracking.stamp + 1 : tracking.stamp,
    })
  }

  const freshSet = new Set(tracking.fresh)
  const freshFolded = showMore
    ? 0
    : listed.slice(1).filter((suggestion) => freshSet.has(suggestion.question)).length

  useEffect(() => {
    if (tracking.stamp === 0) return
    const stamp = tracking.stamp
    const timer = window.setTimeout(() => {
      setTracking((current) =>
        current.stamp === stamp ? { ...current, fresh: [] } : current,
      )
    }, FRESH_MARK_MS)
    return () => window.clearTimeout(timer)
  }, [tracking.stamp])

  useEffect(() => {
    if (!callId) return
    let cancelled = false
    callRestService
      .listQuestionOutcomes(callId)
      .then((list) => {
        if (cancelled) return
        setOutcomes(Object.fromEntries(list.map((item) => [item.question, item.outcome])))
      })
      .catch(() => {
        // The buttons still work; earlier choices are just not shown.
      })
    return () => {
      cancelled = true
    }
  }, [callId])

  const choose = async (
    suggestion: QuestionSuggestionViewModel,
    outcome: QuestionOutcomeChoice,
  ) => {
    if (!callId) return
    setSaving(suggestion.question)
    setSaveError(null)
    try {
      await callRestService.recordQuestionOutcome(
        callId,
        suggestion.question,
        suggestion.targetCategory,
        outcome,
      )
      setOutcomes((current) => ({ ...current, [suggestion.question]: outcome }))
    } catch {
      setSaveError('Could not save your choice. Try again.')
    } finally {
      setSaving(null)
    }
  }

  // The same as clicking the top question's button: the one on screen,
  // even while the list is held. Nothing while a choice is being saved, or
  // when that question already has this choice.
  useImperativeHandle(controlRef, () => ({
    chooseTop: (outcome) => {
      const top = listed[0]
      if (!top || !callId || !isCallActive || saving !== null) return
      if (outcomes[top.question] === outcome) return
      void choose(top, outcome)
    },
  }))

  return (
    <section
      className="panel panel--highlight next-question-panel"
      onPointerEnter={() => setHeld(suggestions)}
      onPointerLeave={() => setHeld(null)}
      onFocus={() => setHeld((current) => current ?? suggestions)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
          setHeld(null)
        }
      }}
    >
      <p className="panel__label">
        Suggested questions
      </p>

      <h4 className="live-call__metric-title">
        Ask next
      </h4>

      {listed.length > 0 ? (
        <>
          <ol className="question-list">
            {visible.map((suggestion, index) => {
              const chosen = outcomes[suggestion.question] ?? null
              const isFresh = freshSet.has(suggestion.question)
              return (
                <li
                  className={[
                    'question-list__item',
                    chosen ? 'question-list__item--handled' : '',
                    isFresh ? 'question-list__item--new' : '',
                  ].filter(Boolean).join(' ')}
                  key={suggestion.question}
                >
                  <span className="question-list__rank" aria-hidden="true">
                    {index + 1}
                  </span>
                  <div className="question-list__body">
                    <div className="live-call__question">
                      <p className="live-call__question-text" lang={suggestion.language}>
                        “{suggestion.question}”
                      </p>

                      {suggestion.questionEnglish && (
                        <p className="live-call__question-english" lang="en">
                          {suggestion.questionEnglish}
                        </p>
                      )}
                    </div>

                    <p className="question-list__about">
                      {isFresh && (
                        <span className="question-list__new-tag">New</span>
                      )}
                      <span className="live-call__turn-category">
                        {suggestion.targetCategory}
                      </span>
                      <span className="live-call__evidence">{suggestion.reason}</span>
                    </p>

                    {callId && isCallActive && (
                      <div className="question-outcome">
                        <button
                          type="button"
                          className={`button${chosen === 'accepted' ? '' : ' button--secondary'}`}
                          aria-pressed={chosen === 'accepted'}
                          disabled={saving === suggestion.question}
                          onClick={() => void choose(suggestion, 'accepted')}
                        >
                          {chosen === 'accepted' ? 'Accepted' : 'Accept'}
                        </button>
                        <button
                          type="button"
                          className={`button${chosen === 'skipped' ? '' : ' button--secondary'}`}
                          aria-pressed={chosen === 'skipped'}
                          disabled={saving === suggestion.question}
                          onClick={() => void choose(suggestion, 'skipped')}
                        >
                          {chosen === 'skipped' ? 'Skipped' : 'Skip'}
                        </button>
                        {chosen && (
                          <span className="customer-panel__muted">You can change this.</span>
                        )}
                      </div>
                    )}
                  </div>
                </li>
              )
            })}
          </ol>
          {moreCount > 0 && (
            <button
              type="button"
              className="text-link question-list__more"
              aria-expanded={showMore}
              onClick={() => setShowMore((current) => !current)}
            >
              {showMore
                ? 'Show only the top question'
                : `${moreCount === 1
                  ? 'Show 1 more question'
                  : `Show ${moreCount} more questions`}${freshFolded > 0 ? ` (${freshFolded} new)` : ''}`}
            </button>
          )}
          {saveError && (
            <p className="review-form__error" role="alert">
              {saveError}
            </p>
          )}
        </>
      ) : (
        <p className="live-call__compact-empty">
          {emptyMessage}
        </p>
      )}
    </section>
  )
}
