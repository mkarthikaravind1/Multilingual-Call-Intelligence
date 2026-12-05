import { afterEach, describe, expect, it, vi } from 'vitest'

import { apiClient } from '../api/client'
import { AuthService } from './AuthService'
import { AUTH_SESSION_KEY, decodeJwtClaims, readSessionToken, writeSessionToken } from './session'

// A token as the server makes one; the signature is not checked here.
function token(claims: Record<string, unknown>): string {
  const encode = (value: unknown) =>
    btoa(JSON.stringify(value)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
  return `${encode({ alg: 'HS256' })}.${encode(claims)}.signature`
}

const inAnHour = () => Math.floor(Date.now() / 1000) + 3600

afterEach(() => {
  vi.unstubAllGlobals()
  apiClient.setAccessToken(null)
})

describe('session storage', () => {
  it('reads the claims of a token', () => {
    expect(decodeJwtClaims(token({ sub: 'u1', role: 'ICR' }))).toMatchObject({ sub: 'u1', role: 'ICR' })
    expect(decodeJwtClaims('not-a-token')).toEqual({})
    expect(decodeJwtClaims('a.%%%.c')).toEqual({})
  })

  it('keeps the token for this tab only, and drops a damaged entry', () => {
    writeSessionToken('t1')
    expect(readSessionToken()).toBe('t1')

    sessionStorage.setItem(AUTH_SESSION_KEY, '{broken')
    expect(readSessionToken()).toBeNull()
    expect(sessionStorage.getItem(AUTH_SESSION_KEY)).toBeNull()
  })
})

describe('AuthService', () => {
  it('signs in with the role from the token', async () => {
    const signed = token({ sub: 'u1', role: 'SUPERVISOR', exp: inAnHour() })
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ access_token: signed, token_type: 'bearer' }), { status: 200 }),
      ),
    )
    const auth = new AuthService()

    const session = await auth.login('lead@dealer.com', 'a-long-password')

    expect(session.role).toBe('SUPERVISOR')
    expect(auth.isAuthenticated()).toBe(true)
    expect(apiClient.getAccessToken()).toBe(signed)
    expect(readSessionToken()).toBe(signed)
  })

  it('knows no role it does not recognise', () => {
    writeSessionToken(token({ role: 'SUPERUSER', exp: inAnHour() }))

    expect(new AuthService().getRole()).toBeNull()
  })

  it('drops an expired token when the page opens', () => {
    writeSessionToken(token({ role: 'ICR', exp: Math.floor(Date.now() / 1000) - 10 }))

    const auth = new AuthService()

    expect(auth.isAuthenticated()).toBe(false)
    expect(readSessionToken()).toBeNull()
  })

  it('signs out here at once and tells the server with the old token', () => {
    const signed = token({ role: 'ICR', exp: inAnHour() })
    writeSessionToken(signed)
    const fetch = vi.fn().mockResolvedValue(new Response(null, { status: 204 }))
    vi.stubGlobal('fetch', fetch)
    const auth = new AuthService()

    auth.signOut()

    expect(auth.isAuthenticated()).toBe(false)
    expect(readSessionToken()).toBeNull()
    const [url, init] = fetch.mock.calls[0]
    expect(String(url)).toMatch(/\/api\/v1\/auth\/logout$/)
    expect((init.headers as Headers).get('Authorization')).toBe(`Bearer ${signed}`)
    expect(init.keepalive).toBe(true)
  })

  it('shares one renewal between everyone who asks at once', async () => {
    writeSessionToken(token({ role: 'ICR', exp: inAnHour() }))
    const renewed = token({ role: 'ICR', exp: inAnHour() + 60 })
    const fetch = vi
      .fn()
      .mockResolvedValue(new Response(JSON.stringify({ access_token: renewed }), { status: 200 }))
    vi.stubGlobal('fetch', fetch)
    const auth = new AuthService()

    const [first, second] = await Promise.all([auth.refresh(), auth.refresh()])

    expect(fetch).toHaveBeenCalledOnce()
    expect(first.accessToken).toBe(renewed)
    expect(second).toBe(first)
  })
})
