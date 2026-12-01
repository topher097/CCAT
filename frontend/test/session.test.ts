import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { configureClient } from '../src/api/client'
import { useSessionStore } from '../src/stores/session'
import { jsonResponse, bodyOf, mockRoutes } from './helpers'

const ME = {
  authenticated: true,
  username: 'cmendres',
  roles: ['auditor', 'coordinator'],
  csrf_token: 'csrf-123',
}
const SEASON = { id: 1, name: '2026', xmas_date: '2026-12-25' }

beforeEach(() => {
  setActivePinia(createPinia())
  configureClient({ csrfToken: () => null, onUnauthorized: () => {} })})

describe('session store', () => {
  it('logs in, loads me and the active season, keeps state in memory', async () => {
    mockRoutes([
      (url) =>
        url.includes('/auth/login')
          ? jsonResponse(204, null)
          : undefined,
      (url) => (url.includes('/auth/me') ? jsonResponse(200, ME) : undefined),
      (url) =>
        url.includes('/seasons/current') ? jsonResponse(200, SEASON) : undefined,
    ])
    const session = useSessionStore()

    await expect(session.login('cmendres')).resolves.toBe(true)

    expect(session.authenticated).toBe(true)
    expect(session.username).toBe('cmendres')
    expect(session.roles).toEqual(['auditor', 'coordinator'])
    expect(session.csrfToken).toBe('csrf-123')
    expect(session.season).toEqual(SEASON)
    expect(session.hasRole('admin')).toBe(false)
    expect(session.hasRole('auditor')).toBe(true)
    // Never persisted (§7.2).
    expect(localStorage.length).toBe(0)
  })

  it('maps a 401 login to the unknown-user state', async () => {
    mockRoutes([
      (url) =>
        url.includes('/auth/login')
          ? jsonResponse(401, {
              detail: { code: 'unauthenticated', message: 'unknown user' },
            })
          : undefined,
    ])
    const session = useSessionStore()

    await expect(session.login('nobody')).resolves.toBe(false)
    expect(session.loginError).toEqual({
      status: 401,
      message: 'Unknown or inactive user.',
    })
    expect(session.authenticated).toBe(false)
  })

  it('exposes 403 (non-dev mode) and 429 (rate limit) states', async () => {
    mockRoutes([
      (url) =>
        url.includes('/auth/login')
          ? jsonResponse(403, {
              detail: { code: 'auth_mode', message: 'dev only' },
            })
          : undefined,
    ])
    const session = useSessionStore()
    await session.login('cmendres')
    expect(session.loginError?.status).toBe(403)
    expect(session.loginError?.message).toContain('development')

    mockRoutes([
      (url) =>
        url.includes('/auth/login')
          ? jsonResponse(429, {
              detail: { code: 'rate_limited', message: 'slow down' },
            })
          : undefined,
    ])
    await session.login('cmendres')
    expect(session.loginError?.status).toBe(429)
    expect(session.loginError?.message).toContain('Too many')
  })

  it('requests an OTP code and reports the 403 allowlist message verbatim', async () => {
    const message =
      'This email is not allowed. Contact coppercountryangeltree@gmail.com.'
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/auth/request-code')
          ? jsonResponse(403, {
              detail: { code: 'email_not_authorized', message },
            })
          : undefined,
    ])
    const session = useSessionStore()

    await expect(session.requestLoginCode('x@example.com')).resolves.toBe(false)
    expect(session.loginError).toEqual({ status: 403, message })
    expect(bodyOf(fetchMock.mock.calls[0]!)).toEqual({
      email: 'x@example.com',
    })

    mockRoutes([
      (url) =>
        url.includes('/auth/request-code')
          ? jsonResponse(204, null)
          : undefined,
    ])
    await expect(session.requestLoginCode('x@example.com')).resolves.toBe(true)
    expect(session.loginError).toBeNull()
  })

  it('surfaces 429 and 503 during the OTP flow', async () => {
    const session = useSessionStore()

    mockRoutes([
      (url) =>
        url.includes('/auth/request-code')
          ? jsonResponse(429, {
              detail: { code: 'rate_limited', message: 'Slow down.' },
            })
          : undefined,
    ])
    await expect(session.requestLoginCode('x@example.com')).resolves.toBe(false)
    expect(session.loginError).toEqual({ status: 429, message: 'Slow down.' })

    mockRoutes([
      (url) =>
        url.includes('/auth/request-code')
          ? jsonResponse(503, {
              detail: { code: 'mail_unavailable', message: 'No mail transport.' },
            })
          : undefined,
    ])
    await expect(session.requestLoginCode('x@example.com')).resolves.toBe(false)
    expect(session.loginError?.status).toBe(503)
    expect(session.loginError?.message).toContain('No mail transport.')
  })

  it('verifies an OTP code, posts remember and restores the session', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/auth/verify-code') ? jsonResponse(204, null) : undefined,
      (url) => (url.includes('/auth/me') ? jsonResponse(200, ME) : undefined),
      (url) =>
        url.includes('/seasons/current') ? jsonResponse(200, SEASON) : undefined,
    ])
    const session = useSessionStore()

    await expect(
      session.verifyLoginCode('cmendres@example.com', '123456', true),
    ).resolves.toBe(true)
    expect(bodyOf(fetchMock.mock.calls[0]!)).toEqual({
      email: 'cmendres@example.com',
      code: '123456',
      remember: true,
    })
    expect(session.authenticated).toBe(true)
  })

  it('restore returns false and clears identity without a session', async () => {
    mockRoutes([
      (url) =>
        url.includes('/auth/me')
          ? jsonResponse(200, {
              authenticated: false,
              username: null,
              roles: [],
              csrf_token: '',
            })
          : undefined,
    ])
    const session = useSessionStore()
    await expect(session.restore()).resolves.toBe(false)
    expect(session.me).toBeNull()
    expect(session.season).toBeNull()
  })

  it('logout revokes and clears all cached identity', async () => {
    mockRoutes([
      (url) => (url.includes('/auth/me') ? jsonResponse(200, ME) : undefined),
      (url) =>
        url.includes('/seasons/current') ? jsonResponse(200, SEASON) : undefined,
      (url) =>
        url.includes('/auth/logout') ? jsonResponse(204, null) : undefined,
    ])
    const session = useSessionStore()
    await session.restore()
    expect(session.authenticated).toBe(true)

    await session.logout()
    expect(session.me).toBeNull()
    expect(session.season).toBeNull()
    expect(session.roles).toEqual([])
  })

  it('clears local state even when the logout request fails', async () => {
    mockRoutes([
      (url) => (url.includes('/auth/me') ? jsonResponse(200, ME) : undefined),
      (url) =>
        url.includes('/seasons/current') ? jsonResponse(200, SEASON) : undefined,
      (url) => {
        if (url.includes('/auth/logout')) {
          throw new TypeError('offline')
        }
        return undefined
      },
    ])
    const session = useSessionStore()
    await session.restore()
    await session.logout()
    expect(session.me).toBeNull()
  })
})
