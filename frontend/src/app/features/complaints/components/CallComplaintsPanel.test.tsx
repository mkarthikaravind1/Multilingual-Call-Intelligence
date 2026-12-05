import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { ApiError } from '../../../api/errors'
import { complaintRestService } from '../services/complaintRestService'
import type { CallComplaintsDto, ComplaintDto } from '../types/dto'
import { CallComplaintsPanel } from './CallComplaintsPanel'

// The card is tested by what it is given, not by its own layout.
vi.mock('./ComplaintLifecycleCard', () => ({
  ComplaintLifecycleCard: ({ complaint, compact }: { complaint: ComplaintDto; compact?: boolean }) => (
    <p>
      {compact ? 'earlier' : 'this call'}: {complaint.category}
    </p>
  ),
}))

function complaint(category: string, overrides: Partial<ComplaintDto> = {}): ComplaintDto {
  return {
    complaint_id: `CALL-1:${category}`,
    call_id: 'CALL-1',
    category,
    status: 'detected',
    is_open: true,
    follow_up_required: false,
    customer_id: 'cust-1',
    first_detected_at: 1,
    last_updated_at: 1,
    allowed_actions: [],
    events: [],
    ...overrides,
  }
}

function answer(data: Partial<CallComplaintsDto>) {
  vi.spyOn(complaintRestService, 'getCallComplaints').mockResolvedValue({
    call_id: 'CALL-1',
    customer_id: 'cust-1',
    complaints: [],
    customer_history: [],
    ...data,
  })
}

describe('CallComplaintsPanel', () => {
  it('lists the call’s complaints and the customer’s open earlier ones', async () => {
    answer({
      complaints: [complaint('Cost')],
      customer_history: [
        complaint('Hygiene', { complaint_id: 'CALL-0:Hygiene', call_id: 'CALL-0' }),
        complaint('Parts Availability', {
          complaint_id: 'CALL-0:Parts',
          call_id: 'CALL-0',
          is_open: false,
          status: 'resolved',
        }),
      ],
    })

    render(<CallComplaintsPanel callId="CALL-1" isCallActive />)

    expect(await screen.findByText('this call: Cost')).toBeInTheDocument()
    expect(screen.getByText('earlier: Hygiene')).toBeInTheDocument()
    expect(screen.queryByText('earlier: Parts Availability')).not.toBeInTheDocument()
  })

  it('shows the resolved earlier ones on request', async () => {
    answer({
      customer_history: [
        complaint('Parts Availability', { is_open: false, status: 'resolved' }),
      ],
    })
    render(<CallComplaintsPanel callId="CALL-1" isCallActive={false} />)

    await userEvent.setup().click(await screen.findByRole('button', { name: 'Show all 1' }))

    expect(screen.getByText('earlier: Parts Availability')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Show open only' })).toBeInTheDocument()
  })

  it('says complaints will appear during a call, and that none was found after it', async () => {
    answer({})
    const { unmount } = render(<CallComplaintsPanel callId="CALL-1" isCallActive />)
    expect(await screen.findByText(/appear here as soon as they are detected/)).toBeInTheDocument()
    unmount()

    answer({})
    render(<CallComplaintsPanel callId="CALL-1" isCallActive={false} />)
    expect(await screen.findByText('No complaint was detected on this call.')).toBeInTheDocument()
  })

  it('asks to identify the customer before showing their history', async () => {
    answer({ customer_id: null })

    render(<CallComplaintsPanel callId="CALL-1" isCallActive />)

    expect(await screen.findByText(/Identify the customer/)).toBeInTheDocument()
  })

  it('shows why the complaints could not be loaded', async () => {
    vi.spyOn(complaintRestService, 'getCallComplaints').mockRejectedValue(
      new ApiError(403, 'You cannot open this call.'),
    )

    render(<CallComplaintsPanel callId="CALL-1" isCallActive />)

    expect(await screen.findByText('You cannot open this call.')).toBeInTheDocument()
  })
})
