import { describe, expect, it } from 'vitest'

import { humanizeLabel } from './text'
import { formatCallDuration, formatElapsedSeconds, formatRecordTimestamp } from './time'
import { complaintStatusTone, lineToneKey, sentimentTone } from './tone'

describe('time', () => {
  it.each([
    [0, '0:00'],
    [5.9, '0:05'],
    [65, '1:05'],
    [3600, '60:00'],
    [-3, '0:00'],
    [Number.NaN, '0:00'],
  ])('%s seconds read %s', (seconds, text) => {
    expect(formatElapsedSeconds(seconds)).toBe(text)
  })

  it('shows a dash for a call with no wall-clock start', () => {
    expect(formatRecordTimestamp(0)).toBe('—')
  })

  it('shows a call in progress, or how long it took', () => {
    expect(formatCallDuration(100, null)).toBe('In progress')
    expect(formatCallDuration(100, 190)).toBe('1:30')
  })
})

describe('tones and labels', () => {
  it('colours complaint statuses and sentiments', () => {
    expect(complaintStatusTone('UNRESOLVED')).toBe('danger')
    expect(complaintStatusTone('covered')).toBe('success')
    expect(complaintStatusTone('something new')).toBe('neutral')
    expect(sentimentTone('frustrated')).toBe('danger')
    expect(sentimentTone('NEUTRAL')).toBe('neutral')
  })

  it('knows only the line tones it can show', () => {
    expect(lineToneKey('ESCALATING')).toBe('escalating')
    expect(lineToneKey('angry')).toBeNull()
    expect(lineToneKey(null)).toBeNull()
  })

  it('turns server values into readable labels', () => {
    expect(humanizeLabel('pending_review')).toBe('Pending review')
    expect(humanizeLabel('NOT_RAISED')).toBe('Not raised')
  })
})
