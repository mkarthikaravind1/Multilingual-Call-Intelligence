import { useCallback, useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'

import { toUserErrorMessage } from '../api/errors'
import { StatePanel } from '../components/StatePanel'
import { EscalationCard } from '../features/escalation/components/EscalationCard'
import { useAuth } from '../auth/useAuth'
import { useKeepSessionAlive } from '../auth/useKeepSessionAlive'
import type { EscalationViewModel } from '../features/escalation/types/view-models'
import { callRestService } from '../features/live-call/services/callRestService'
import { CallHeader } from '../features/live-call/components/CallHeader'
import { ClickToCallForm } from '../features/live-call/components/ClickToCallForm'
import { NoDialNotice } from '../features/live-call/components/NoDialNotice'
import { AlertsPanel } from '../features/live-call/components/AlertsPanel'
import { ComplaintPanel } from '../features/live-call/components/ComplaintPanel'
import {
  NextQuestionPanel,
  type NextQuestionControl,
} from '../features/live-call/components/NextQuestionPanel'
import { RecordingPanel } from '../features/live-call/components/RecordingPanel'
import { ServiceEstimatePanel } from '../features/live-call/components/ServiceEstimatePanel'
import { ShortcutHelp } from '../features/live-call/components/ShortcutHelp'
import {
  TranscriptPanel,
  type TranscriptControl,
} from '../features/live-call/components/TranscriptPanel'
import { useLiveShortcuts, useShortcutSetting } from '../features/live-call/hooks/useLiveShortcuts'
import type { LiveShortcut } from '../features/live-call/liveShortcuts'
import { useLiveCall } from '../features/live-call/hooks/useLiveCall'
import { LIVE_SESSION_PARAM, isCallDetailsView } from '../features/live-call/liveCallMode'
import { TestAudioPanel } from '../features/test-audio/components/TestAudioPanel'
import { useTestAudioReplay } from '../features/test-audio/hooks/useTestAudioReplay'
import { customerRestService } from '../features/customer/services/customerRestService'
import type { CallCustomerDto } from '../features/customer/types/dto'

function newestEscalation(
  ...candidates: (EscalationViewModel | null)[]
): EscalationViewModel | null {
  return candidates.reduce<EscalationViewModel | null>(
    (newest, candidate) =>
      candidate && (!newest || candidate.updatedAt > newest.updatedAt) ? candidate : newest,
    null,
  )
}

export function LiveCallPage() {
  const [searchParams, setSearchParams] = useSearchParams()

  const callId = searchParams.get('call_id')?.trim() ?? ''
  const isLiveSession = Boolean(callId) && !isCallDetailsView(searchParams)
  const { session } = useAuth()
  const canManageEscalations = session?.role === 'SUPERVISOR'
  // A supervisor's acknowledge/resolve, shown until the next poll catches up.
  const [savedEscalation, setSavedEscalation] = useState<EscalationViewModel | null>(null)

  const liveCall = useLiveCall(callId || null)
  const isCallActive = liveCall.call?.status.toLowerCase() === 'active'

  // Keyboard shortcuts (H, A, S, Home, ?), only once a call is open.
  const questionsRef = useRef<NextQuestionControl | null>(null)
  const transcriptRef = useRef<TranscriptControl | null>(null)
  const [shortcutsEnabled, setShortcutsEnabled] = useShortcutSetting()
  const [showShortcuts, setShowShortcuts] = useState(false)
  const closeShortcuts = useCallback(() => setShowShortcuts(false), [])
  const handleShortcut = (shortcut: LiveShortcut) => {
    if (!liveCall.call) return
    switch (shortcut) {
      case 'hold':
        // Exactly as the button allows it.
        if (isCallActive && !liveCall.isChangingHold && !liveCall.isCompleting) {
          void liveCall.setOnHold(liveCall.call.phase !== 'on_hold')
        }
        break
      case 'accept':
        questionsRef.current?.chooseTop('accepted')
        break
      case 'skip':
        questionsRef.current?.chooseTop('skipped')
        break
      case 'newest':
        transcriptRef.current?.jumpToLatest()
        break
      case 'help':
        setShowShortcuts((open) => !open)
        break
    }
  }
  useLiveShortcuts(handleShortcut, shortcutsEnabled && Boolean(callId))

  // Who the call is with, for the header: the call's customer record. Read
  // when the call opens and again when it ends (it may be identified late).
  const [customer, setCustomer] = useState<CallCustomerDto | null>(null)
  useEffect(() => {
    if (!callId) return
    let cancelled = false
    customerRestService
      .getCallCustomer(callId)
      .then((response) => {
        if (!cancelled) setCustomer(response)
      })
      .catch(() => {
        // The header falls back to "Customer not identified yet".
      })
    return () => {
      cancelled = true
    }
  }, [callId, isCallActive])
  const shownCustomer = customer?.call_id === callId ? customer : null

  // Shows a call started on this page: a manual call or a test-audio call.
  const openLiveCall = useCallback(
    (startedCallId: string) => {
      setSearchParams({ call_id: startedCallId, [LIVE_SESSION_PARAM]: '1' })
    },
    [setSearchParams],
  )

  const testAudio = useTestAudioReplay(openLiveCall)

  // A call in progress (or a test recording still playing) must never be
  // cut off by the session timing out.
  useKeepSessionAlive(
    liveCall.call?.status.toLowerCase() === 'active' ||
      ['preparing', 'streaming', 'ending'].includes(testAudio.phase),
  )

  const [isStarting, setIsStarting] = useState(false)
  const [startError, setStartError] = useState<string | null>(null)
  // Start new call rings real phones when the phone system and this user's
  // dial target allow it; otherwise it says why, and a call is opened only
  // when the user asks to record one without dialling.
  const [canPlaceCalls, setCanPlaceCalls] = useState(false)
  // Why calls cannot be placed; null until known or when it could not be checked.
  const [noDialReason, setNoDialReason] = useState<string | null>(null)
  const [startPanel, setStartPanel] = useState<'none' | 'dial' | 'no-dial'>('none')

  useEffect(() => {
    let cancelled = false
    callRestService
      .getClickToCallStatus()
      .then((status) => {
        if (!cancelled) {
          setCanPlaceCalls(status.available)
          setNoDialReason(status.reason)
        }
      })
      .catch(() => {
        // An older server: the notice says it could not be checked.
      })
    return () => {
      cancelled = true
    }
  }, [])

  const startNewCall = useCallback(() => {
    setStartError(null)
    setStartPanel(canPlaceCalls ? 'dial' : 'no-dial')
  }, [canPlaceCalls])

  const closeStartPanel = useCallback(() => {
    setStartPanel('none')
    setStartError(null)
  }, [])

  const recordWithoutDialling = useCallback(async () => {
    setIsStarting(true)
    setStartError(null)
    try {
      const created = await callRestService.startManualCall()
      setStartPanel('none')
      openLiveCall(created.call_id)
    } catch (err) {
      setStartError(toUserErrorMessage(err, 'Unable to start a new call.'))
    } finally {
      setIsStarting(false)
    }
  }, [openLiveCall])

  const callCustomer = useCallback(
    async (customerNumber: string) => {
      setIsStarting(true)
      setStartError(null)

      try {
        const created = await callRestService.startClickToCall(customerNumber)
        setStartPanel('none')
        openLiveCall(created.call_id)
      } catch (err) {
        setStartError(toUserErrorMessage(err, 'Unable to call the customer.'))
      } finally {
        setIsStarting(false)
      }
    },
    [openLiveCall],
  )

  return (
    <section className="page-shell live-call-page">
      <CallHeader
        key={callId || 'empty'}
        call={liveCall.call}
        connectionStatus={liveCall.connectionStatus}
        isLoading={liveCall.isLoading}
        isCompleting={liveCall.isCompleting}
        isStarting={isStarting}
        isLiveSession={isLiveSession}
        onStartCall={startNewCall}
        onCompleteCall={() => {
          void liveCall.completeCall()
        }}
        onSetHold={(onHold) => {
          void liveCall.setOnHold(onHold)
        }}
        isChangingHold={liveCall.isChangingHold}
        loggingStatuses={liveCall.analysis?.loggingStatuses ?? []}
        sentiment={liveCall.analysis?.sentiment ?? null}
        customer={
          shownCustomer && {
            name: shownCustomer.customer?.name ?? null,
            number: shownCustomer.caller_number,
            vehicle:
              shownCustomer.vehicles.find(
                (vehicle) => vehicle.vehicle_id === shownCustomer.selected_vehicle_id,
              )?.registration_number ?? null,
          }
        }
      >
        {startPanel === 'dial' && (
          <ClickToCallForm
            isCalling={isStarting}
            onCall={(customerNumber) => {
              void callCustomer(customerNumber)
            }}
            onCancel={closeStartPanel}
          />
        )}
        {startPanel === 'no-dial' && (
          <NoDialNotice
            reason={noDialReason}
            isStarting={isStarting}
            onRecordWithoutDialling={() => {
              void recordWithoutDialling()
            }}
            onCancel={closeStartPanel}
          />
        )}
        {canManageEscalations && <TestAudioPanel replay={testAudio} />}
      </CallHeader>


      {liveCall.error && (
        <div
          className="live-call__error"
          role="alert"
        >
          <strong>Live call issue</strong>
          <span>{liveCall.error}</span>
        </div>
      )}

      {startError && (
        <div
          className="live-call__error"
          role="alert"
        >
          <strong>Could not start a call</strong>
          <span>{startError}</span>
        </div>
      )}

      {!callId && (
        <div className="live-call__setup panel">
          <div>
            <h3>
              Before you start a call
            </h3>

            <ul className="live-call__tips">
              <li>
                Use a headset or a good-quality microphone; clear audio gives
                a more accurate transcript.
              </li>
              <li>
                Take the call somewhere quiet, and let one person speak at a
                time.
              </li>
              <li>
                {canPlaceCalls ? (
                  <>
                    Press <strong>Start new call</strong> and enter the
                    customer's number. Your phone rings first, then the
                    customer's.
                  </>
                ) : (
                  <>
                    Your account cannot ring phones from here. Press{' '}
                    <strong>Start new call</strong> to see why, or to record a
                    call taken on another phone.
                  </>
                )}{' '}
                The transcript, complaints, tone and suggested questions update
                live as you talk.
              </li>
              <li>
                Press <strong>Complete call</strong> when it ends to get the
                post-call summary.
              </li>
            </ul>
          </div>
        </div>
      )}

      {callId && liveCall.isLoading && !liveCall.call && (
        <StatePanel
          variant="loading"
          title={`Opening call ${callId}`}
          description="Loading the conversation and connecting to the live intelligence stream."
        />
      )}

      {callId && liveCall.call && (
        <>
          <div className="shortcut-help__opener">
            <button
              type="button"
              className="text-link shortcut-help__link"
              aria-expanded={showShortcuts}
              onClick={() => setShowShortcuts((open) => !open)}
            >
              Keyboard shortcuts{shortcutsEnabled ? ' (?)' : ': off'}
            </button>
          </div>
          {showShortcuts && (
            <ShortcutHelp
              onClose={closeShortcuts}
              enabled={shortcutsEnabled}
              onEnabledChange={setShortcutsEnabled}
            />
          )}

          {/* Laid out by urgency: the transcript gets the wide column; what
              needs acting on now (alerts, escalation, the next question)
              sits beside its top, and on a narrow screen above it. */}
          <div className="live-workspace">
            <div className="live-workspace__transcript">
              <TranscriptPanel
                // A new call starts afresh: no fade-ins or read-outs carried over.
                key={callId}
                controlRef={transcriptRef}
                transcript={liveCall.transcript}
                mode="live"
                liveActivity={
                  isCallActive
                    ? {
                        onHold: liveCall.call.phase === 'on_hold',
                        aiStatus: liveCall.analysis?.aiStatus ?? null,
                      }
                    : null
                }
              />
            </div>

            <div className="live-workspace__urgent">
              <AlertsPanel
                alerts={liveCall.analysis?.alerts ?? []}
                isCallActive={isCallActive}
              />

              <EscalationCard
                key={callId}
                escalation={newestEscalation(
                  liveCall.analysis?.escalation ?? null,
                  savedEscalation?.callId === callId ? savedEscalation : null,
                )}
                isCallActive={isCallActive}
                canManage={canManageEscalations}
                compact
                onUpdated={setSavedEscalation}
              />

              <NextQuestionPanel
                suggestions={liveCall.analysis?.questionSuggestions ?? []}
                callId={callId}
                isCallActive={isCallActive}
                isReady={liveCall.analysis !== null}
                controlRef={questionsRef}
              />
            </div>

            <div className="live-workspace__rest">
              <ComplaintPanel
                complaints={
                  liveCall.analysis?.complaints ?? []
                }
              />

              <section className="panel">
                <h4 className="live-call__panel-title">Service estimate</h4>
                <ServiceEstimatePanel
                  estimate={liveCall.analysis?.serviceEstimate ?? null}
                  showTitle={false}
                />
              </section>

              {canManageEscalations && !isCallActive && (
                <RecordingPanel key={`recording-${callId}`} callId={callId} />
              )}
            </div>
          </div>
        </>
      )}
    </section>
  )
}