import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import type { UserRole } from '../api/types/auth'
import { AuthContext, type AuthContextValue } from '../auth/auth-context'
import { AppRoutes } from './AppRoutes'

// Each page and the frame around it are stand-ins: these tests are about
// who reaches which page, not about the pages.
function stub(name: string) {
  return { [name]: () => <p>page: {name}</p> }
}
vi.mock('../shell/AppShell', () => ({
  AppShell: ({ title, children }: { title: string; children: ReactNode }) => (
    <main>
      <h1>{title}</h1>
      {children}
    </main>
  ),
}))
vi.mock('../pages/LoginPage', () => stub('LoginPage'))
vi.mock('../pages/DashboardPage', () => stub('DashboardPage'))
vi.mock('../pages/LiveCallPage', () => stub('LiveCallPage'))
vi.mock('../pages/PostCallAnalysisPage', () => stub('PostCallAnalysisPage'))
vi.mock('../pages/AiImprovementCenterPage', () => stub('AiImprovementCenterPage'))
vi.mock('../pages/AdministrationPage', () => stub('AdministrationPage'))
vi.mock('../pages/EscalationsPage', () => stub('EscalationsPage'))
vi.mock('../pages/ComplaintsPage', () => stub('ComplaintsPage'))
vi.mock('../pages/PriceListPage', () => stub('PriceListPage'))
vi.mock('../pages/ReportsPage', () => stub('ReportsPage'))
vi.mock('../pages/LiveCallsPage', () => stub('LiveCallsPage'))
vi.mock('../pages/AuditLogPage', () => stub('AuditLogPage'))
vi.mock('../pages/AiLogPage', () => stub('AiLogPage'))

function auth(role: UserRole | null): AuthContextValue {
  return {
    session: role ? { accessToken: 't', role, expiresAt: null, provisional: false } : null,
    isAuthenticated: role !== null,
    isLoading: false,
    login: vi.fn(),
    logout: vi.fn(),
    refreshSession: vi.fn(),
    clearUnauthorized: vi.fn(),
    statusMessage: null,
  }
}

async function landOn(path: string, role: UserRole | null): Promise<string> {
  render(
    <AuthContext.Provider value={auth(role)}>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
      </MemoryRouter>
    </AuthContext.Provider>,
  )
  const page = await screen.findByText(/^page: /)
  return page.textContent?.replace('page: ', '') ?? ''
}

describe('who reaches which page', () => {
  it.each([
    // Not signed in: the sign-in page, wherever they were going.
    ['/dashboard', null, 'LoginPage'],
    ['/administration', null, 'LoginPage'],
    ['/', null, 'LoginPage'],
    // Executives work on calls, and see no supervisor or admin page.
    ['/live-call', 'ICR', 'LiveCallPage'],
    ['/complaints', 'ICR', 'ComplaintsPage'],
    ['/escalations', 'ICR', 'DashboardPage'],
    ['/reports', 'ICR', 'DashboardPage'],
    ['/administration', 'ICR', 'DashboardPage'],
    // Supervisors.
    ['/escalations', 'SUPERVISOR', 'EscalationsPage'],
    ['/live-calls', 'SUPERVISOR', 'LiveCallsPage'],
    ['/price-list', 'SUPERVISOR', 'PriceListPage'],
    ['/reports', 'SUPERVISOR', 'ReportsPage'],
    ['/administration', 'SUPERVISOR', 'DashboardPage'],
    // Admins set the system up and read; they do not work on calls.
    ['/administration', 'ADMIN', 'AdministrationPage'],
    ['/administration/audit-log', 'ADMIN', 'AuditLogPage'],
    ['/administration/ai-log', 'ADMIN', 'AiLogPage'],
    ['/live-call', 'ADMIN', 'DashboardPage'],
    ['/escalations', 'ADMIN', 'DashboardPage'],
    ['/price-list', 'ADMIN', 'DashboardPage'],
    // Management reads the reports and nothing else.
    ['/dashboard', 'MANAGEMENT', 'ReportsPage'],
    ['/live-call', 'MANAGEMENT', 'ReportsPage'],
    ['/administration', 'MANAGEMENT', 'ReportsPage'],
    // Unknown addresses go home.
    ['/no-such-page', 'ICR', 'DashboardPage'],
  ] as const)('%s as %s shows %s', async (path, role, page) => {
    expect(await landOn(path, role)).toBe(page)
  })

  it('sends an old call-history link to the call’s analysis', async () => {
    expect(await landOn('/call-history?call_id=CALL-000003', 'SUPERVISOR')).toBe(
      'PostCallAnalysisPage',
    )
  })

  it('titles a call opened from a list "Call details"', async () => {
    await landOn('/live-call?call_id=CALL-000003', 'ICR')

    expect(screen.getByRole('heading', { name: 'Call details' })).toBeInTheDocument()
  })
})
