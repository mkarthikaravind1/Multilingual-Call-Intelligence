import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { ComplaintDto } from '../features/complaints/types/dto'
import { ComplaintsPage } from './ComplaintsPage'

const service = vi.hoisted(() => ({
  listQueue: vi.fn(),
  listCategories: vi.fn(),
}))
vi.mock('../features/complaints/services/complaintRestService', () => ({
  complaintRestService: service,
}))
vi.mock('../features/complaints/components/ComplaintLifecycleCard', () => ({
  ComplaintLifecycleCard: ({
    complaint,
    groupedBy,
  }: {
    complaint: { category: string }
    groupedBy?: string
  }) => (
    <article data-grouped-by={groupedBy ?? 'none'} data-testid="complaint-card">
      {complaint.category}
    </article>
  ),
}))

function complaint(
  callId: string,
  category: string,
  customerId: string | null,
  extra: Partial<ComplaintDto> = {},
): ComplaintDto {
  return {
    complaint_id: `${callId}:${category}`,
    call_id: callId,
    category,
    status: 'detected',
    is_open: true,
    follow_up_required: false,
    customer_id: customerId,
    customer_name: customerId === null ? null : 'Asha Patel',
    vehicle_registration: null,
    call_started_at: 1_700_000_000,
    icr_name: 'Mira',
    customer_lines: [],
    first_detected_at: 1_700_000_000,
    last_updated_at: 1_700_000_100,
    allowed_actions: [],
    events: [],
    ...extra,
  }
}

function renderPage() {
  return render(
    <MemoryRouter>
      <ComplaintsPage />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  window.localStorage.clear()
  service.listQueue.mockReset().mockResolvedValue([])
  service.listCategories.mockReset().mockResolvedValue([
    { name: 'Cost', description: null, built_in: true, candidate_id: null },
    { name: 'Custom, Theme', description: 'Accepted theme', built_in: false, candidate_id: 'c1' },
  ])
})

describe('ComplaintsPage', () => {
  it('passes selected categories and stages as separate filters', async () => {
    const user = userEvent.setup()
    renderPage()

    await screen.findByText('No open complaints')
    await user.click(await screen.findByRole('checkbox', { name: 'Custom, Theme' }))
    await user.click(screen.getByRole('checkbox', { name: 'Outcome' }))

    await waitFor(() =>
      expect(service.listQueue).toHaveBeenLastCalledWith('open', {
        categories: ['Custom, Theme'],
        stages: ['outcome'],
      }),
    )
  })

  it('groups known customers together and keeps unidentified callers grouped by call', async () => {
    service.listQueue.mockResolvedValue([
      complaint('CALL-1', 'Cost', 'CUSTOMER-1'),
      complaint('CALL-2', 'Hygiene', 'CUSTOMER-1', { is_open: false }),
      complaint('CALL-3', 'Communication', null),
    ])
    const user = userEvent.setup()
    renderPage()

    await screen.findByText('Communication')
    await user.click(screen.getByRole('radio', { name: 'Customer' }))

    expect(await screen.findByRole('heading', { name: 'Asha Patel' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'CALL-3' })).toBeInTheDocument()
    const cards = screen.getAllByTestId('complaint-card')
    expect(cards.find((card) => card.textContent === 'Cost')).toHaveAttribute(
      'data-grouped-by',
      'customer',
    )
    expect(cards.find((card) => card.textContent === 'Communication')).toHaveAttribute(
      'data-grouped-by',
      'call',
    )
  })
})
