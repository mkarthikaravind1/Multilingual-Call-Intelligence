import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import { ApiError } from '../../api/errors'
import { AuthContext, type AuthContextValue } from '../../auth/auth-context'
import { LoginForm } from './LoginForm'

function renderForm(login: AuthContextValue['login'], from?: string) {
  const value: AuthContextValue = {
    session: null,
    isAuthenticated: false,
    isLoading: false,
    login,
    logout: vi.fn(),
    refreshSession: vi.fn(),
    clearUnauthorized: vi.fn(),
    statusMessage: null,
  }
  render(
    <AuthContext.Provider value={value}>
      <MemoryRouter initialEntries={[{ pathname: '/login', state: from ? { from } : null }]}>
        <Routes>
          <Route path="/login" element={<LoginForm />} />
          <Route path="*" element={<p>arrived</p>} />
        </Routes>
      </MemoryRouter>
    </AuthContext.Provider>,
  )
}

async function signIn(email: string, password: string) {
  const user = userEvent.setup()
  if (email) await user.type(screen.getByLabelText('Email'), email)
  if (password) await user.type(screen.getByLabelText('Password'), password)
  await user.click(screen.getByRole('button', { name: 'Sign in' }))
}

describe('LoginForm', () => {
  it('asks for a valid email before asking the server', async () => {
    const login = vi.fn()
    renderForm(login)

    await signIn('not-an-email', 'secret')

    expect(screen.getByRole('alert')).toHaveTextContent('Please enter a valid email address.')
    expect(login).not.toHaveBeenCalled()
  })

  it('asks for the password', async () => {
    const login = vi.fn()
    renderForm(login)

    await signIn('agent@dealer.com', '')

    expect(screen.getByRole('alert')).toHaveTextContent('Password is required.')
    expect(login).not.toHaveBeenCalled()
  })

  it('signs in with the trimmed email and goes where the user was going', async () => {
    const login = vi.fn().mockResolvedValue(undefined)
    renderForm(login, '/complaints')

    await signIn('  agent@dealer.com ', 'correct-horse')

    expect(login).toHaveBeenCalledWith('agent@dealer.com', 'correct-horse')
    expect(await screen.findByText('arrived')).toBeInTheDocument()
  })

  it('shows the server’s reason, such as too many attempts', async () => {
    const login = vi
      .fn()
      .mockRejectedValue(new ApiError(429, 'Too many failed sign-in attempts. Try again in 15 minutes.'))
    renderForm(login)

    await signIn('agent@dealer.com', 'wrong')

    expect(await screen.findByRole('alert')).toHaveTextContent('Too many failed sign-in attempts')
  })

  it('shows a general message for anything else', async () => {
    renderForm(vi.fn().mockRejectedValue(new Error('network')))

    await signIn('agent@dealer.com', 'pw')

    expect(await screen.findByRole('alert')).toHaveTextContent('Unable to sign in. Please try again.')
  })
})
