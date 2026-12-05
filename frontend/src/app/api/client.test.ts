import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiClient } from './client'
import { ApiError, getErrorMessage, toUserErrorMessage } from './errors'

function answer(status: number, body: unknown = '') {
  const text = typeof body === 'string' ? body : JSON.stringify(body)
  return vi.fn().mockResolvedValue(new Response(text, { status }))
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('ApiClient', () => {
  it('sends the token and JSON to the server it was given', async () => {
    const fetch = answer(200, { ok: true })
    vi.stubGlobal('fetch', fetch)
    const client = new ApiClient('https://api.example.com/')
    client.setAccessToken('token-1')

    const result = await client.post<{ ok: boolean }>('api/v1/things', { a: 1 })

    expect(result).toEqual({ ok: true })
    const [url, init] = fetch.mock.calls[0]
    expect(url).toBe('https://api.example.com/api/v1/things')
    expect(init.method).toBe('POST')
    expect(init.body).toBe('{"a":1}')
    const headers = init.headers as Headers
    expect(headers.get('Authorization')).toBe('Bearer token-1')
    expect(headers.get('Content-Type')).toBe('application/json')
  })

  it('sends no token when signed out', async () => {
    const fetch = answer(200, {})
    vi.stubGlobal('fetch', fetch)

    await new ApiClient('https://api.example.com').get('/x')

    expect((fetch.mock.calls[0][1].headers as Headers).has('Authorization')).toBe(false)
  })

  it('lets the browser set the type of a file upload', async () => {
    const fetch = answer(200, {})
    vi.stubGlobal('fetch', fetch)

    await new ApiClient('https://api.example.com').request('/upload', {
      method: 'POST',
      body: new FormData(),
    })

    expect((fetch.mock.calls[0][1].headers as Headers).has('Content-Type')).toBe(false)
  })

  it('gives the server’s message and signs out on 401', async () => {
    vi.stubGlobal('fetch', answer(401, { detail: 'Your session has ended.' }))
    const onUnauthorized = vi.fn()
    const client = new ApiClient('https://api.example.com')
    client.setErrorHandlers({ onUnauthorized })

    const error = await client.get('/x').catch((caught: unknown) => caught)

    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).status).toBe(401)
    expect((error as ApiError).message).toBe('Your session has ended.')
    expect(onUnauthorized).toHaveBeenCalledOnce()
  })

  it('does not sign out for a quiet request', async () => {
    vi.stubGlobal('fetch', answer(401, { detail: 'No' }))
    const onUnauthorized = vi.fn()
    const client = new ApiClient('https://api.example.com')
    client.setErrorHandlers({ onUnauthorized })

    await expect(client.request('/x', {}, true)).rejects.toBeInstanceOf(ApiError)
    expect(onUnauthorized).not.toHaveBeenCalled()
  })

  it('reports a server it cannot reach as such', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))

    await expect(new ApiClient('https://api.example.com').get('/x')).rejects.toMatchObject({
      status: 500,
      message: 'Unable to reach the server. Please try again.',
    })
  })

  it('returns nothing for an empty answer', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 204 })))

    await expect(new ApiClient('https://api.example.com').get('/x')).resolves.toBeUndefined()
  })
})

describe('error messages', () => {
  it('reads FastAPI’s detail, text or list, and falls back', () => {
    expect(getErrorMessage({ detail: 'Too many lines.' }, 'x')).toBe('Too many lines.')
    expect(getErrorMessage({ detail: [{ msg: 'Field required' }] }, 'x')).toBe('Field required')
    expect(getErrorMessage({ message: 'Oops' }, 'x')).toBe('Oops')
    expect(getErrorMessage('<html>', 'Request failed.')).toBe('Request failed.')
  })

  it('shows a user the message of any error', () => {
    expect(toUserErrorMessage(new ApiError(422, 'Password too weak'), 'x')).toBe('Password too weak')
    expect(toUserErrorMessage(new Error('Boom'), 'x')).toBe('Boom')
    expect(toUserErrorMessage(null, 'Fallback')).toBe('Fallback')
  })
})
