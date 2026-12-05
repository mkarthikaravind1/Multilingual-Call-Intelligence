import { describe, expect, it } from 'vitest'

import {
  formatCallDirection,
  formatCallerLabel,
  formatCallPhase,
  toCallMetadataViewModel,
  toQuestionSuggestionViewModel,
  toTranscriptTurnViewModel,
} from './toViewModel'

describe('server data to screen data', () => {
  it('fills what an older server leaves out of a line', () => {
    const line = toTranscriptTurnViewModel({
      utterance_id: 'u1',
      transcript: 'Brake noise',
      speaker_role: 'CUSTOMER',
      languages: ['en'],
      start_time: 1,
      end_time: 2,
    })

    expect(line).toMatchObject({
      utteranceId: 'u1',
      confidence: null,
      sentiment: null,
      complaintCategories: [],
      multiCategory: false,
      voiceTone: null,
      sentimentVoiceAdjusted: false,
    })
  })

  it('keeps a call’s details and defaults the missing ones', () => {
    const call = toCallMetadataViewModel({
      call_id: 'CALL-000007',
      status: 'ACTIVE',
      start_time: 100,
      end_time: null,
      utterance_count: 3,
      customer_name: 'Asha',
    })

    expect(call).toMatchObject({
      callId: 'CALL-000007',
      phase: null,
      holdSeconds: 0,
      customerName: 'Asha',
      vehicleRegistration: null,
      direction: null,
    })
  })

  it('keeps the English version of a question, and English by default', () => {
    const asked = {
      question: 'பிரேக் எப்போது சத்தம் வருது?',
      target_category: 'brakes',
      priority: 1,
      reason: 'Brake noise mentioned',
      source: 'llm',
      confidence: null,
    }

    const tamil = toQuestionSuggestionViewModel({
      ...asked,
      language: 'ta',
      question_en: 'When does the brake make the noise?',
    })
    const older = toQuestionSuggestionViewModel(asked)

    expect(tamil.language).toBe('ta')
    expect(tamil.questionEnglish).toBe('When does the brake make the noise?')
    expect(older.language).toBe('en')
    expect(older.questionEnglish).toBeNull()
  })
})

describe('labels', () => {
  it('names the phase, or tells it from the status', () => {
    expect(formatCallPhase('on_hold', 'ACTIVE')).toBe('On hold')
    expect(formatCallPhase(null, 'COMPLETED')).toBe('Ended')
    expect(formatCallPhase(undefined, 'ACTIVE')).toBe('Connected')
  })

  it('names the direction', () => {
    expect(formatCallDirection('inbound')).toBe('Incoming')
    expect(formatCallDirection('outbound')).toBe('Outgoing')
    expect(formatCallDirection(null)).toBeNull()
  })

  it('labels the caller as far as known', () => {
    const base = toCallMetadataViewModel({
      call_id: 'CALL-1',
      status: 'ACTIVE',
      start_time: 0,
      end_time: null,
      utterance_count: 0,
    })

    expect(formatCallerLabel(base)).toBe('Unknown caller')
    expect(formatCallerLabel({ ...base, customerName: 'Asha' })).toBe('Asha')
    expect(
      formatCallerLabel({ ...base, customerName: 'Asha', vehicleRegistration: 'TN01AB1234' }),
    ).toBe('Asha(TN01AB1234)')
  })
})
