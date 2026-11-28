import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '../api/errors'
import { PostCallAnalysisPage } from './PostCallAnalysisPage'

const mocks = vi.hoisted(() => ({
  role: 'SUPERVISOR',
  getCall: vi.fn(),
  getAnalysis: vi.fn(),
}))
vi.mock('../auth/useAuth', () => ({
  useAuth: () => ({ session: { role: mocks.role } }),
}))
vi.mock('../features/live-call/services/callRestService', () => ({
  callRestService: {
    getCall: mocks.getCall,
    getAnalysis: mocks.getAnalysis,
  },
}))

function renderPage(path = '/post-call-analysis') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <PostCallAnalysisPage />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  mocks.role = 'SUPERVISOR'
  mocks.getCall.mockReset()
  mocks.getAnalysis.mockReset()
})

describe('PostCallAnalysisPage', () => {
  it('shows the role-appropriate destination when no call is selected', () => {
    mocks.role = 'MANAGEMENT'
    renderPage()

    expect(screen.getByText('No call selected')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to reports' })).toHaveAttribute('href', '/reports')
    expect(mocks.getCall).not.toHaveBeenCalled()
  })

  it('shows the API error and dashboard link when loading a call fails', async () => {
    mocks.getCall.mockRejectedValue(new ApiError(404, 'Call was not found.'))
    renderPage('/post-call-analysis?call_id=CALL-404')

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not load post-call analysis',
    )
    expect(screen.getByText('Call was not found.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to dashboard' })).toHaveAttribute(
      'href',
      '/dashboard',
    )
    expect(mocks.getCall).toHaveBeenCalledWith('CALL-404')
    expect(mocks.getAnalysis).not.toHaveBeenCalled()
  })
})
