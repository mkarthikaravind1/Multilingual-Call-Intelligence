import { apiClient } from '../../../api/client'

import type {
  CallAnalysisResponseDto,
  CallDirection,
  CallDirectoryDto,
  CallListResponseDto,
  CallResponseDto,
  CallStatsResponseDto,
  CallRecordingDto,
  CompleteCallRequestDto,
  LiveCallsDto,
  LiveCallsFilters,
  QuestionOutcomeChoice,
  QuestionOutcomeDto,
  LiveTokenResponseDto,
  UtteranceRequestDto,
} from '../types/dto'

// Every field is optional; set ones must all match (see GET /api/v1/calls).
export interface CallListFilters {
  // Any of these; empty or missing means all.
  statuses?: Array<'active' | 'completed'>
  // High or critical escalations, open or resolved.
  highEscalation?: boolean
  // Finished calls whose summary rates the customer's tone negative,
  // frustrated or escalating.
  negativeTone?: boolean
  // Part of the customer name or vehicle registration.
  customer?: string
  // Digits that appear in the caller's number.
  phone?: string
  // Epoch seconds; from inclusive, to exclusive.
  startedFrom?: number
  startedTo?: number
  resolvedFrom?: number
  resolvedTo?: number
  locationId?: string
  executiveUserId?: string
  direction?: CallDirection
}

export interface StartCallRequest {
  // Left out: the server gives the call the next number ("CALL-000123").
  call_id?: string
  // null: the server's clock (the browser's may be wrong).
  start_time?: number | null
}

export interface ClickToCallStatusDto {
  available: boolean
  reason: string | null
}

export class CallRestService {
  // Whether Start new call can ring real phones for the signed-in user.
  getClickToCallStatus() {
    return apiClient.get<ClickToCallStatusDto>('/api/v1/click-to-call')
  }

  // Rings the executive's phone, then the customer's.
  startClickToCall(customerNumber: string) {
    return apiClient.post<CallResponseDto>('/api/v1/click-to-call', {
      customer_number: customerNumber,
    })
  }

  startCall(request: StartCallRequest) {
    return apiClient.post<CallResponseDto>(
      '/api/v1/calls',
      request,
    )
  }

  // The server names the call, so user-typed IDs are never used to create
  // calls and two calls can never ask for the same one.
  startManualCall() {
    return this.startCall({ start_time: null })
  }

  listCalls(limit: number, offset: number, filters: CallListFilters = {}) {
    const query = new URLSearchParams({
      limit: String(limit),
      offset: String(offset),
    })
    filters.statuses?.forEach((status) => query.append('status', status))
    if (filters.highEscalation) query.set('high_escalation', 'true')
    if (filters.negativeTone) query.set('negative_tone', 'true')
    if (filters.customer?.trim()) query.set('customer', filters.customer.trim())
    if (filters.phone?.trim()) query.set('phone', filters.phone.trim())
    const bounds: Array<[string, number | undefined]> = [
      ['started_from', filters.startedFrom],
      ['started_to', filters.startedTo],
      ['resolved_from', filters.resolvedFrom],
      ['resolved_to', filters.resolvedTo],
    ]
    for (const [name, value] of bounds) {
      if (value !== undefined) query.set(name, String(value))
    }
    if (filters.locationId) query.set('location_id', filters.locationId)
    if (filters.executiveUserId) query.set('executive_user_id', filters.executiveUserId)
    if (filters.direction) query.set('direction', filters.direction)
    return apiClient.get<CallListResponseDto>(
      `/api/v1/calls?${query.toString()}`,
    )
  }

  getRecording(callId: string) {
    return apiClient.get<CallRecordingDto>(
      `/api/v1/calls/${encodeURIComponent(callId)}/recording`,
    )
  }

  // The decrypted audio (WAV). Each call is logged as a listen.
  getRecordingAudio(callId: string) {
    return apiClient.download(`/api/v1/calls/${encodeURIComponent(callId)}/recording/audio`)
  }

  // A page of the calls in progress, for the supervisor's live view.
  getLiveCalls(limit: number, offset: number, filters: LiveCallsFilters = {}) {
    const query = new URLSearchParams({ limit: String(limit), offset: String(offset) })
    if (filters.locationId) query.set('location_id', filters.locationId)
    if (filters.executiveUserId) query.set('executive_user_id', filters.executiveUserId)
    if (filters.sentiment) query.set('sentiment', filters.sentiment)
    if (filters.alertsOnly) query.set('alerts_only', 'true')
    return apiClient.get<LiveCallsDto>(`/api/v1/live-calls?${query}`)
  }

  listQuestionOutcomes(callId: string) {
    return apiClient.get<QuestionOutcomeDto[]>(
      `/api/v1/calls/${encodeURIComponent(callId)}/question-outcomes`,
    )
  }

  // The executive accepted (will ask) or skipped a suggested question.
  recordQuestionOutcome(
    callId: string,
    question: string,
    targetCategory: string,
    outcome: QuestionOutcomeChoice,
  ) {
    return apiClient.post<QuestionOutcomeDto>(
      `/api/v1/calls/${encodeURIComponent(callId)}/question-outcomes`,
      { question, target_category: targetCategory, outcome },
    )
  }

  getCallDirectory() {
    return apiClient.get<CallDirectoryDto>('/api/v1/call-directory')
  }

  getCallStats() {
    return apiClient.get<CallStatsResponseDto>(
      '/api/v1/call-stats',
    )
  }

  getCall(callId: string) {
    return apiClient.get<CallResponseDto>(
      `/api/v1/calls/${encodeURIComponent(callId)}`,
    )
  }

  submitUtterance(
    callId: string,
    request: UtteranceRequestDto,
  ) {
    return apiClient.post<CallAnalysisResponseDto>(
      `/api/v1/calls/${encodeURIComponent(callId)}/utterances`,
      request,
    )
  }

  // A single-use, short-lived ticket for opening the call's live
  // WebSocket, so the access token never appears in a URL.
  createLiveToken(callId: string) {
    return apiClient.post<LiveTokenResponseDto>(
      `/api/v1/calls/${encodeURIComponent(callId)}/live-token`,
      {},
    )
  }

  getAnalysis(callId: string) {
    return apiClient.get<CallAnalysisResponseDto>(
      `/api/v1/calls/${encodeURIComponent(callId)}/analysis`,
    )
  }

  // The server sets the end time from its own clock.
  // The executive puts the customer on hold (true) or takes them off it.
  setCallOnHold(callId: string, onHold: boolean) {
    return apiClient.post<CallResponseDto>(
      `/api/v1/calls/${encodeURIComponent(callId)}/${onHold ? 'hold' : 'resume'}`,
      {},
    )
  }

  completeCall(
    callId: string,
    request: CompleteCallRequestDto = {},
  ) {
    return apiClient.post<CallResponseDto>(
      `/api/v1/calls/${encodeURIComponent(callId)}/complete`,
      request,
    )
  }
}

export const callRestService = new CallRestService()