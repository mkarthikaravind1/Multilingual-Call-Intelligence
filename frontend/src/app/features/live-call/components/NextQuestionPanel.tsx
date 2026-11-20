import { useEffect, useState } from 'react'

import { callRestService } from '../services/callRestService'
import type { QuestionOutcomeChoice } from '../types/dto'
import type {
  QuestionSuggestionViewModel,
} from '../types/view-models'

type NextQuestionPanelProps = {
  // The suggested questions, the most relevant first.
  suggestions: QuestionSuggestionViewModel[]
  emptyMessage?: string
  // With the call's id, the executive can accept or skip each question
  // while the call is live.
  callId?: string
  isCallActive?: boolean
}

export function NextQuestionPanel({
  suggestions,
  emptyMessage = 'No question to suggest yet.',
  callId,
  isCallActive = false,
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

  const listed = held ?? suggestions
  const visible = showMore ? listed : listed.slice(0, 1)
  const moreCount = listed.length - 1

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
              return (
                <li
                  className={`question-list__item${chosen ? ' question-list__item--handled' : ''}`}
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
                : moreCount === 1
                  ? 'Show 1 more question'
                  : `Show ${moreCount} more questions`}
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
