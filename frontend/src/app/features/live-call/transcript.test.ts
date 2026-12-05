import { describe, expect, it } from 'vitest'

import { lineLang, planAnnouncement, spokenLanguageNames } from './lineLanguage'
import { isCallDetailsView } from './liveCallMode'
import { isKeyMoment, speakerKind } from './transcriptLines'
import { compareTurns, reconcileTranscript } from './transcriptOrder'
import type { TranscriptTurnViewModel } from './types/view-models'

function turn(overrides: Partial<TranscriptTurnViewModel> = {}): TranscriptTurnViewModel {
  return {
    utteranceId: 'u1',
    transcript: 'The brakes squeak.',
    speakerRole: 'CUSTOMER',
    languages: ['en'],
    startTime: 0,
    endTime: 2,
    confidence: 0.9,
    sentiment: null,
    complaintCategories: [],
    multiCategory: false,
    voiceTone: null,
    sentimentVoiceAdjusted: false,
    ...overrides,
  }
}

describe('transcript order', () => {
  it('orders lines by start time, then by id', () => {
    const lines = [
      turn({ utteranceId: 'b', startTime: 5 }),
      turn({ utteranceId: 'c', startTime: 1 }),
      turn({ utteranceId: 'a', startTime: 5 }),
    ]

    expect([...lines].sort(compareTurns).map((line) => line.utteranceId)).toEqual(['c', 'a', 'b'])
  })

  it('returns the same array when nothing changed, so nothing re-renders', () => {
    const previous = [turn({ utteranceId: 'a' }), turn({ utteranceId: 'b', startTime: 3 })]
    const incoming = previous.map((line) => ({ ...line }))

    expect(reconcileTranscript(previous, incoming)).toBe(previous)
  })

  it('keeps unchanged lines and takes the new copy of a changed one', () => {
    const a = turn({ utteranceId: 'a' })
    const b = turn({ utteranceId: 'b', startTime: 3 })
    const changedB = { ...b, transcript: 'The brakes squeal.' }

    const next = reconcileTranscript([a, b], [{ ...a }, changedB])

    expect(next[0]).toBe(a)
    expect(next[1]).toBe(changedB)
  })

  it('lets the server decide which lines exist', () => {
    const a = turn({ utteranceId: 'a' })
    const b = turn({ utteranceId: 'b', startTime: 3 })

    expect(reconcileTranscript([a, b], [{ ...b }]).map((line) => line.utteranceId)).toEqual(['b'])
  })
})

describe('speakers and key moments', () => {
  it.each([
    ['CUSTOMER', 'customer'],
    ['icr', 'icr'],
    ['UNKNOWN', 'unknown'],
    ['', 'unknown'],
  ])('%s is shown as %s', (role, kind) => {
    expect(speakerKind(role)).toBe(kind)
  })

  it('marks a customer complaint or an unhappy customer line', () => {
    expect(isKeyMoment(turn({ complaintCategories: ['brakes'] }))).toBe(true)
    expect(isKeyMoment(turn({ sentiment: 'FRUSTRATED' }))).toBe(true)
    expect(isKeyMoment(turn({ sentiment: 'POSITIVE' }))).toBe(false)
    expect(isKeyMoment(turn())).toBe(false)
  })

  it("never marks the ICR's own lines", () => {
    expect(isKeyMoment(turn({ speakerRole: 'ICR', complaintCategories: ['brakes'] }))).toBe(false)
  })
})

describe('line language', () => {
  it('uses the Indian language only when its script is in the text', () => {
    expect(lineLang(['en', 'ta'], 'Brake work pannanum')).toBe('en')
    expect(lineLang(['en', 'ta'], 'பிரேக் சத்தம் வருது')).toBe('ta')
    expect(lineLang(['ta-IN'], 'Brake')).toBe('ta')
  })

  it('leaves an unknown language to the page', () => {
    expect(lineLang(['fr'], 'Bonjour')).toBeUndefined()
  })

  it('names the languages for a screen reader', () => {
    expect(spokenLanguageNames(['ta', 'en'])).toBe('Tamil and English')
    expect(spokenLanguageNames(['hi', 'ta', 'en'])).toBe('Hindi, Tamil and English')
    expect(spokenLanguageNames(['xx'])).toBe('xx')
  })
})

describe('announcing new lines', () => {
  const line = (id: string, text = 'Hello') => ({ id, speaker: 'Customer', text, lang: 'en' })

  it('reads nothing when the panel opens, then each new line once', () => {
    const opened = planAnnouncement(null, [line('1')])
    expect(opened.lines).toEqual([])

    const next = planAnnouncement(opened.handled, [line('1'), line('2', 'My brakes squeak')])
    expect(next.lines).toEqual([{ text: 'Customer: My brakes squeak', lang: 'en' }])

    expect(planAnnouncement(next.handled, [line('1'), line('2')]).lines).toEqual([])
  })

  it('sums up a burst of lines instead of reading them all', () => {
    const plan = planAnnouncement(new Set(), [line('1'), line('2'), line('3')])

    expect(plan.lines).toEqual([])
    expect(plan.summary).toBe('3 new lines')
  })
})

describe('live call or call details', () => {
  it.each([
    ['call_id=CALL-000001', true],
    ['call_id=CALL-000001&live=1', false],
    ['', false],
    ['call_id=%20', false],
  ])('?%s shows call details: %s', (query, expected) => {
    expect(isCallDetailsView(new URLSearchParams(query))).toBe(expected)
  })
})
