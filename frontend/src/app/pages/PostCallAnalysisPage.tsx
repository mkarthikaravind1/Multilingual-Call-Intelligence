import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { ApiError } from '../api/errors'
import { CallStatusBadge } from '../components/CallStatusBadge'
import { RecordTime } from '../components/RecordTime'
import { StatePanel } from '../components/StatePanel'
import { formatCallDuration } from '../format/time'

import { AiReviewPanel } from '../features/ai-improvement/components/AiReviewPanel'
import { CustomerPanel } from '../features/customer/components/CustomerPanel'
import { customerRestService } from '../features/customer/services/customerRestService'
import type { CallCustomerDto } from '../features/customer/types/dto'
import { EscalationCard } from '../features/escalation/components/EscalationCard'
import { CallComplaintsPanel } from '../features/complaints/components/CallComplaintsPanel'
import { useAuth } from '../auth/useAuth'
import { CallAuditPanel } from '../features/reports/components/CallAuditPanel'
import { SummaryDeliveryPanel } from '../features/customer/components/SummaryDeliveryPanel'
import { adminRestService } from '../features/admin/services/adminRestService'

import {
  toCallAnalysisViewModel,
  toCallMetadataViewModel,
  toTranscriptTurnViewModel,
} from '../features/live-call/adapters/toViewModel'

import {
  callRestService,
} from '../features/live-call/services/callRestService'

import {
  PostCallSummaryPanel,
  type PostCallSummaryState,
} from '../features/live-call/components/PostCallSummaryPanel'
import { ServiceEstimatePanel } from '../features/live-call/components/ServiceEstimatePanel'
import { ToneIndicator } from '../features/live-call/components/ToneIndicator'
import {
  TranscriptPanel,
  type LineFocusRequest,
} from '../features/live-call/components/TranscriptPanel'
import { findComplaintLine } from '../features/live-call/jumpToLine'

import type {
  CallAnalysisViewModel,
  CallMetadataViewModel,
  TranscriptTurnViewModel,
} from '../features/live-call/types/view-models'

// Set to true to show the call audit trail (the audit score) on this page again.
const SHOW_CALL_AUDIT_TRAIL: boolean = false

// The summary is generated right after completion (in the background for
// telephony calls), so a just-completed call is re-checked for a while: often
// at first, then less often. Post-call work (transcribing the call again, the
// final analysis, the summary) can take minutes when the AI is rate limited.
const SUMMARY_POLL_FAST_MS = 3000
const SUMMARY_POLL_FAST_FOR_MS = 30_000
const SUMMARY_POLL_SLOW_MS = 10_000
const SUMMARY_WAIT_MS = 180_000

export function PostCallAnalysisPage() {
  const [searchParams] = useSearchParams()

  const callId = searchParams.get('call_id')?.trim() ?? ''
  const { session } = useAuth()
  const isAdmin = session?.role === 'ADMIN'
  const isManagement = session?.role === 'MANAGEMENT'
  const canManageEscalations = session?.role === 'SUPERVISOR'
  // An admin and a management user only read a finished call: the
  // transcript, the summary, the tone, the estimate and the audit.
  const isReader = isAdmin || isManagement
  const canSeeAudit = canManageEscalations || isReader
  // Keeping the system working is the admin's job too.
  const canRetryProcessing = canManageEscalations || isAdmin
  const home = isManagement
    ? { to: '/reports', label: 'Back to reports', name: 'the reports' }
    : { to: '/dashboard', label: 'Back to dashboard', name: 'the dashboard' }

  const [call, setCall] = useState<CallMetadataViewModel | null>(null)
  const [analysis, setAnalysis] = useState<CallAnalysisViewModel | null>(null)
  const [utterances, setUtterances] = useState<TranscriptTurnViewModel[]>([])
  const [isLoading, setIsLoading] = useState(false)
  const [isCompleting, setIsCompleting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [summaryPollFinishedFor, setSummaryPollFinishedFor] = useState<string | null>(null)
  const [isRetrying, setIsRetrying] = useState(false)
  const [retryNotice, setRetryNotice] = useState<string | null>(null)
  // Who the call was with, for the header. The call itself does not carry
  // it; the customer record (the same one the customer panel shows) does.
  const [customer, setCustomer] = useState<CallCustomerDto | null>(null)
  // A complaint in the summary asked to be shown in the transcript.
  const [lineFocus, setLineFocus] = useState<LineFocusRequest | null>(null)

  // The transcript line each summary complaint was raised on, by category.
  const summaryComplaints = analysis?.postCallSummary?.complaints
  const complaintLines = useMemo(() => {
    const lines = utterances.map((turn) => ({
      id: turn.utteranceId,
      text: turn.transcript,
      categories: turn.complaintCategories,
    }))
    const found: Record<string, string> = {}
    for (const complaint of summaryComplaints ?? []) {
      const lineId = findComplaintLine(lines, complaint.category, complaint.evidence)
      if (lineId) found[complaint.category] = lineId
    }
    return found
  }, [utterances, summaryComplaints])

  useEffect(() => {
    if (!callId) {
      return
    }

    let cancelled = false

    const loadData = async () => {
      setIsLoading(true)
      setError(null)

      try {
        const callResponse = await callRestService.getCall(callId)

        if (cancelled) {
          return
        }

        const analysisResponse = await callRestService.getAnalysis(callId)

        if (cancelled) {
          return
        }

        setCall(toCallMetadataViewModel(callResponse))
        setUtterances(
          callResponse.utterances.map(toTranscriptTurnViewModel),
        )
        setAnalysis(toCallAnalysisViewModel(analysisResponse))
      } catch (err) {
        if (cancelled) {
          return
        }

        setCall(null)
        setAnalysis(null)
        setUtterances([])

        if (err instanceof ApiError) {
          setError(err.message)
        } else {
          setError('Unable to load post-call analysis.')
        }
      } finally {
        if (!cancelled) {
          setIsLoading(false)
        }
      }
    }

    void loadData()

    return () => {
      cancelled = true
    }
  }, [callId])

  // Readers have no customer panel; for them the header is loaded here.
  // (For everyone else the panel loads it and reports it back.)
  useEffect(() => {
    if (!callId || !isReader) return
    let cancelled = false
    customerRestService
      .getCallCustomer(callId)
      .then((response) => {
        if (!cancelled) setCustomer(response)
      })
      .catch(() => {
        // The header falls back to "Customer not identified".
      })
    return () => {
      cancelled = true
    }
  }, [callId, isReader])

  const shownCustomer = customer?.call_id === callId ? customer : null
  const customerName = shownCustomer?.customer?.name ?? call?.customerName ?? null
  const callerNumber = shownCustomer?.caller_number ?? call?.callerNumber ?? null
  const vehicleRegistration =
    shownCustomer?.vehicles.find((vehicle) => vehicle.vehicle_id === shownCustomer.selected_vehicle_id)
      ?.registration_number ??
    call?.vehicleRegistration ??
    null

  const isActiveCall = call?.status.toLowerCase() === 'active'
  const isCompletedCall = call?.status.toLowerCase() === 'completed'
  const hasSummary = Boolean(analysis?.postCallSummary)
  const hasSpeech = (call?.utteranceCount ?? 0) > 0

  const isWaitingForSummary =
    isCompletedCall &&
    Boolean(analysis) &&
    !hasSummary &&
    hasSpeech &&
    summaryPollFinishedFor !== callId

  useEffect(() => {
    if (!isWaitingForSummary) {
      return
    }

    let cancelled = false
    let timeoutId: number | undefined
    const startedAt = Date.now()

    // One check at a time: the next is scheduled only once this one has
    // answered, so a slow server never gets overlapping requests.
    const check = async () => {
      try {
        const analysisResponse = await callRestService.getAnalysis(callId)
        if (!cancelled) {
          setAnalysis(toCallAnalysisViewModel(analysisResponse))
        }
      } catch {
        // Keep showing the last successful analysis.
      }
      if (cancelled) {
        return
      }
      const waited = Date.now() - startedAt
      if (waited >= SUMMARY_WAIT_MS) {
        setSummaryPollFinishedFor(callId)
        return
      }
      schedule(waited < SUMMARY_POLL_FAST_FOR_MS ? SUMMARY_POLL_FAST_MS : SUMMARY_POLL_SLOW_MS)
    }
    const schedule = (delay: number) => {
      timeoutId = window.setTimeout(() => void check(), delay)
    }
    schedule(SUMMARY_POLL_FAST_MS)

    return () => {
      cancelled = true
      window.clearTimeout(timeoutId)
    }
  }, [callId, isWaitingForSummary])

  const handleCompleteCall = async () => {
    if (!callId || !isActiveCall) {
      return
    }

    setIsCompleting(true)
    setError(null)

    try {
      await callRestService.completeCall(callId)

      const callResponse = await callRestService.getCall(callId)
      const analysisResponse = await callRestService.getAnalysis(callId)

      setCall(toCallMetadataViewModel(callResponse))
      setUtterances(
        callResponse.utterances.map(toTranscriptTurnViewModel),
      )
      setAnalysis(toCallAnalysisViewModel(analysisResponse))
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message)
      } else {
        setError('Unable to complete the call.')
      }
    } finally {
      setIsCompleting(false)
    }
  }

  const handleRetryProcessing = async () => {
    setIsRetrying(true)
    setRetryNotice(null)
    try {
      const result = await adminRestService.retryPostCall(callId)
      if (result.repaired) {
        setAnalysis(toCallAnalysisViewModel(await callRestService.getAnalysis(callId)))
      } else {
        setRetryNotice('Post-call processing failed again. Check the server logs.')
      }
    } catch (err) {
      setRetryNotice(err instanceof ApiError ? err.message : 'Unable to retry post-call processing.')
    } finally {
      setIsRetrying(false)
    }
  }

  const summaryState: PostCallSummaryState = hasSummary
    ? 'available'
    : isActiveCall
      ? 'active_call'
      : !hasSpeech
        ? 'no_speech'
        : isWaitingForSummary
          ? 'generating'
          : 'unavailable'

  return (
    <section className="page-shell">
      {callId && (
        <div className="page-shell__header page-shell__header--actions">
          <Link className="button button--secondary" to={home.to}>
            {home.label}
          </Link>
        </div>
      )}

      {!callId && (
        <StatePanel
          title="No call selected"
          description={`Choose a call from ${home.name} to review its transcript, complaints, service estimate and post-call summary.`}
          action={
            <Link className="button" to={home.to}>
              {home.label}
            </Link>
          }
        />
      )}

      {callId && isLoading && (
        <StatePanel variant="loading" title={`Loading call ${callId}…`} />
      )}

      {callId && !isLoading && error && (
        <StatePanel
          variant="error"
          title={call ? 'Could not complete the call' : 'Could not load post-call analysis'}
          description={error}
        />
      )}

      {callId && !isLoading && call && analysis && (
        <>
          <div className="panel">
            <div className="section-heading">
              <div className="post-call__identity">
                <h3 className="section-title">
                  {customerName ?? callerNumber ?? 'Customer not identified'}
                </h3>
                <div className="post-call__call-line">
                  {vehicleRegistration && (
                    <span className="post-call__vehicle">{vehicleRegistration}</span>
                  )}
                  {customerName && callerNumber && <span>{callerNumber}</span>}
                  <span>{call.callId}</span>
                  <span>
                    <RecordTime seconds={call.startTime} />
                  </span>
                  <span>
                    Duration: <strong>{formatCallDuration(call.startTime, call.endTime)}</strong>
                  </span>
                </div>
              </div>

              <div className="button-row">
                <CallStatusBadge status={call.status} phase={call.phase} />
                {isAdmin && (
                  <Link
                    className="text-link"
                    to={`/administration/ai-log?call_id=${encodeURIComponent(call.callId)}`}
                  >
                    AI log for this call
                  </Link>
                )}
                {isActiveCall && !isReader && (
                  <button
                    type="button"
                    className="button"
                    onClick={() => void handleCompleteCall()}
                    disabled={isCompleting}
                  >
                    {isCompleting ? 'Completing…' : 'Complete call'}
                  </button>
                )}
              </div>
            </div>
          </div>

          <PostCallSummaryPanel
            state={summaryState}
            summary={analysis.postCallSummary}
            complaintLines={complaintLines}
            onShowLine={(utteranceId) => setLineFocus({ utteranceId, nonce: Date.now() })}
            onCheckAgain={
              isCompletedCall && hasSpeech ? () => setSummaryPollFinishedFor(null) : undefined
            }
          />

          {summaryState === 'unavailable' && canRetryProcessing && (
            <section className="panel">
              <p className="panel__label">Post-call processing</p>
              <p className="customer-panel__muted">
                Post-call processing did not finish for this call. It is retried automatically; you
                can also retry it now.
              </p>
              <div className="button-row">
                <button
                  type="button"
                  className="button"
                  disabled={isRetrying}
                  onClick={() => void handleRetryProcessing()}
                >
                  {isRetrying ? 'Retrying…' : 'Retry post-call processing'}
                </button>
              </div>
              {retryNotice && (
                <p className="review-form__error" role="alert">
                  {retryNotice}
                </p>
              )}
            </section>
          )}

          {/* What happens next sits right under the summary: the message to
              the customer and the complaints still to follow up. */}
          {!isReader && (
            <section className="panel">
              <p className="panel__label">Customer follow-up</p>
              <div className="integration-grid">
                <SummaryDeliveryPanel
                  callId={call.callId}
                  isCallActive={isActiveCall}
                  refreshToken={`${call.status}:${hasSummary}`}
                />
              </div>
            </section>
          )}

          {!isReader && (
            <CallComplaintsPanel
              callId={call.callId}
              isCallActive={isActiveCall}
              refreshToken={call.status}
            />
          )}

          <div className="live-call__workspace-grid">
            <div className="live-call__main-column">
              <TranscriptPanel transcript={utterances} focusRequest={lineFocus} />
            </div>

            <aside className="live-call__side-column">
              <EscalationCard
                key={call.callId}
                escalation={analysis.escalation}
                isCallActive={isActiveCall}
                canManage={canManageEscalations}
                onUpdated={(escalation) =>
                  setAnalysis((current) => (current ? { ...current, escalation } : current))
                }
              />
              {!isReader && (
                <CustomerPanel callId={call.callId} onCustomerChange={setCustomer} />
              )}
              <section className="panel">
                <p className="panel__label">Service estimate</p>
                <ServiceEstimatePanel
                  estimate={analysis.serviceEstimate}
                  emptyMessage={
                    isActiveCall
                      ? 'No estimate for this call yet.'
                      : 'No service estimate was produced for this call.'
                  }
                />
              </section>
              <ToneIndicator sentiment={analysis.sentiment} />
            </aside>
          </div>

          {!isReader && <AiReviewPanel callId={call.callId} />}

          {/* The audit trail is for checking who did what; folded away so it
              does not push the call itself down the page. */}
          {SHOW_CALL_AUDIT_TRAIL && canSeeAudit && (
            <details className="post-call__more">
              <summary>Call audit trail</summary>
              <CallAuditPanel callId={call.callId} refreshToken={`${call.status}:${hasSummary}`} />
            </details>
          )}
        </>
      )}
    </section>
  )
}
