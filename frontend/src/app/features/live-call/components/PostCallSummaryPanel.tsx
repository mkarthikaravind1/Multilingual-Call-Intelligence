import { StatePanel } from '../../../components/StatePanel'
import { ComplaintStatusBadge, SentimentBadge } from '../../../components/ToneBadges'
import type { PostCallSummaryViewModel } from '../types/view-models'

export type PostCallSummaryState =
  | 'available'
  | 'active_call'
  | 'no_speech'
  | 'generating'
  | 'unavailable'

type PostCallSummaryPanelProps = {
  state: PostCallSummaryState
  summary: PostCallSummaryViewModel | null
  // The transcript line each complaint was raised on, by category; a
  // complaint with a line gets "Show in transcript".
  complaintLines?: Readonly<Record<string, string>>
  onShowLine?: (utteranceId: string) => void
  // Looks for the summary again (a completed call whose summary has not
  // arrived yet); none for calls where that cannot help.
  onCheckAgain?: () => void
}

function SummaryStatus({
  state,
  onCheckAgain,
}: {
  state: Exclude<PostCallSummaryState, 'available'>
  onCheckAgain?: () => void
}) {
  switch (state) {
    case 'active_call':
      return (
        <StatePanel
          compact
          title="Summary not generated yet"
          description="The post-call summary is generated automatically when this call is completed."
        />
      )
    case 'no_speech':
      return (
        <StatePanel
          compact
          title="No speech recorded"
          description="No utterances were recorded on this call, so there is nothing to summarise."
        />
      )
    case 'generating':
      return (
        <StatePanel
          compact
          variant="loading"
          title="Generating post-call summary…"
          description="The summary is created when a call completes. This usually takes a few seconds."
        />
      )
    case 'unavailable':
      return (
        <StatePanel
          compact
          title="No post-call summary yet"
          description="No summary is stored for this call yet. After a call, it can take a few minutes when the AI service is busy. If it still does not appear, its post-call processing did not finish."
          action={
            onCheckAgain && (
              <button type="button" className="button button--secondary" onClick={onCheckAgain}>
                Check again
              </button>
            )
          }
        />
      )
  }
}

const STATE_BADGES: Record<PostCallSummaryState, { label: string; tone: string }> = {
  available: { label: 'Summary ready', tone: 'success' },
  generating: { label: 'Generating', tone: 'warning' },
  active_call: { label: 'Call in progress', tone: 'active' },
  no_speech: { label: 'No speech', tone: 'neutral' },
  unavailable: { label: 'Not available', tone: 'neutral' },
}

export function PostCallSummaryPanel({
  state,
  summary,
  complaintLines = {},
  onShowLine,
  onCheckAgain,
}: PostCallSummaryPanelProps) {
  const effectiveState = state === 'available' && !summary ? 'unavailable' : state
  const stateBadge = STATE_BADGES[effectiveState]

  return (
    <section className="panel">
      <div className="section-heading">
        <h3 className="section-title">Post-call summary</h3>
        <span className={`badge badge--${stateBadge.tone}`}>{stateBadge.label}</span>
      </div>

      {effectiveState !== 'available' || !summary ? (
        <SummaryStatus
          state={effectiveState === 'available' ? 'unavailable' : effectiveState}
          onCheckAgain={onCheckAgain}
        />
      ) : (
        <>
          <p className="panel__label">What the call was about</p>
          <p className="summary-text summary-text--lead">{summary.overallSummary}</p>

          <div className="action-summary">
            <section className="action-summary__section">
              <h4 className="action-summary__title">Issues raised</h4>
              {summary.complaints.length === 0 ? (
                <p className="action-summary__empty">No complaints on this call.</p>
              ) : (
                <ul className="action-summary__issues">
                  {summary.complaints.map((complaint, index) => {
                    const lineId = complaintLines[complaint.category]
                    return (
                    // Summaries stored before 5 Dec 2026 can name a category twice.
                    <li key={`${complaint.category}-${index}`}>
                      <div className="list-card__meta">
                        <strong>{complaint.category}</strong>
                        <ComplaintStatusBadge status={complaint.status} />
                        {lineId && onShowLine && (
                          <button
                            type="button"
                            className="text-link action-summary__show-line"
                            aria-label={`Show where ${complaint.category} was raised in the transcript`}
                            onClick={() => onShowLine(lineId)}
                          >
                            Show in transcript
                          </button>
                        )}
                      </div>
                      <p>{complaint.description}</p>
                      {complaint.evidence && (
                        <p className="action-summary__evidence">
                          Customer said: “{complaint.evidence}”
                          {complaint.confidence !== null &&
                            ` · ${Math.round(complaint.confidence * 100)}% sure`}
                        </p>
                      )}
                    </li>
                    )
                  })}
                </ul>
              )}
            </section>

            <section className="action-summary__section">
              <h4 className="action-summary__title">What we promised</h4>
              {summary.actionsPromised.length === 0 ? (
                <p className="action-summary__empty">Nothing was promised on this call.</p>
              ) : (
                <ul className="bullet-list">
                  {summary.actionsPromised.map((action) => (
                    <li key={action}>{action}</li>
                  ))}
                </ul>
              )}
            </section>

            <section
              className={`action-summary__section${
                summary.unresolvedIssues.length > 0 ? ' action-summary__section--open' : ''
              }`}
            >
              <h4 className="action-summary__title">Still open</h4>
              {summary.unresolvedIssues.length === 0 ? (
                <p className="action-summary__empty">Nothing was left open.</p>
              ) : (
                <ul className="bullet-list">
                  {summary.unresolvedIssues.map((issue) => (
                    <li key={issue}>{issue}</li>
                  ))}
                </ul>
              )}
            </section>

            <section className="action-summary__section">
              <h4 className="action-summary__title">Next step</h4>
              <span
                className={`badge badge--${summary.followUpRequired ? 'warning' : 'success'}`}
              >
                {summary.followUpRequired ? 'Follow-up required' : 'No follow-up needed'}
              </span>
              {summary.customerSummary && (
                <>
                  <p className="action-summary__subtitle">Message for the customer</p>
                  <p className="summary-callout">{summary.customerSummary}</p>
                </>
              )}
            </section>
          </div>

          <div className="action-summary__facts">
            <span>
              Customer tone <SentimentBadge label={summary.sentiment.label} />
              <small className="fact__note">
                {Math.round(summary.sentiment.confidence * 100)}% sure
              </small>
            </span>
            {summary.languages.length > 0 && (
              <span>
                Languages{' '}
                {summary.languages.map((language) => (
                  <span key={language} className="badge">
                    {language.toUpperCase()}
                  </span>
                ))}
              </span>
            )}
          </div>
        </>
      )}
    </section>
  )
}
