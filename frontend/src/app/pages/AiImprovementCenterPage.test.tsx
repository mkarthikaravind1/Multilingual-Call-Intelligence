import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  ActiveImprovementDto,
  LearningCandidateDto,
} from '../features/ai-improvement/types/dto'
import { AiImprovementCenterPage } from './AiImprovementCenterPage'

const service = vi.hoisted(() => ({
  role: 'SUPERVISOR',
  listCandidates: vi.fn(),
  listImprovements: vi.fn(),
  approveCandidate: vi.fn(),
  rejectCandidate: vi.fn(),
  deactivateImprovement: vi.fn(),
}))
vi.mock('../auth/useAuth', () => ({
  useAuth: () => ({ session: { role: service.role } }),
}))
vi.mock('../features/ai-improvement/services/learningRestService', () => ({
  learningRestService: service,
}))

function candidate(extra: Partial<LearningCandidateDto> = {}): LearningCandidateDto {
  return {
    candidate_id: 'candidate-1',
    improvement_type: 'complaint_detection',
    title: 'Recognize billing complaints',
    description: 'Only flag billing concerns the customer actually raises.',
    evidence: [],
    occurrence_count: 3,
    confidence: 0.9,
    status: 'pending_review',
    created_at: 1_700_000_000,
    reviewed_at: null,
    ...extra,
  }
}

function improvement(): ActiveImprovementDto {
  return {
    improvement_id: 'improvement-1',
    candidate_id: 'candidate-1',
    component: 'complaint_detection',
    guidance: 'Only flag billing concerns the customer actually raises.',
    proposed_behavior: 'Use evidence from the call.',
    status: 'active',
    activated_at: 1_700_000_100,
    deactivated_at: null,
    usage_count: 0,
    feedback_count: 0,
    effectiveness_status: 'not_enough_evidence',
    effect: 'not_enough_data',
    outputs_before: 0,
    corrections_before: 0,
    outputs_after: 0,
    corrections_after: 0,
  }
}

function renderPage() {
  return render(
    <MemoryRouter>
      <AiImprovementCenterPage />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  service.role = 'SUPERVISOR'
  service.listCandidates.mockReset().mockResolvedValue([candidate()])
  service.listImprovements.mockReset().mockResolvedValue([])
  service.approveCandidate.mockReset().mockResolvedValue(candidate({ status: 'approved' }))
  service.rejectCandidate.mockReset()
  service.deactivateImprovement.mockReset()
})

describe('AiImprovementCenterPage', () => {
  it('lets a supervisor approve a suggestion and shows the activated improvement', async () => {
    service.listImprovements
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([improvement()])
    const user = userEvent.setup()
    renderPage()

    expect(await screen.findByText('Recognize billing complaints')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Approve' }))

    expect(await screen.findByRole('status')).toHaveTextContent(
      'Recognize billing complaints” was approved and is now in use.',
    )
    expect(
      screen.getAllByText('Only flag billing concerns the customer actually raises.'),
    ).toHaveLength(1)
    expect(service.approveCandidate).toHaveBeenCalledWith('candidate-1')
    expect(service.listImprovements).toHaveBeenCalledTimes(2)
  })

  it('shows ICRs suggestions without supervisor review controls', async () => {
    service.role = 'ICR'
    renderPage()

    expect(await screen.findByText('Recognize billing complaints')).toBeInTheDocument()
    expect(screen.queryByRole('tab')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    expect(screen.getByText(/A supervisor approves or rejects each one/)).toBeInTheDocument()
  })
})
