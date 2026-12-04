import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
  configureClient: vi.fn(),
}))

vi.mock('../src/api/client', () => {
  class ApiError extends Error {
    status: number
    code: string
    context: Record<string, unknown>
    constructor(
      status: number,
      code: string,
      message: string,
      context: Record<string, unknown> = {},
    ) {
      super(message)
      this.status = status
      this.code = code
      this.context = context
    }
  }
  return {
    api: { get: mocks.get, post: mocks.post, patch: mocks.patch },
    configureClient: mocks.configureClient,
    ApiError,
  }
})

import { createAppRouter, routes } from '../src/router'
import { formDirty, setDirty } from '../src/composables/useDirtyGuard'
import { handleUnauthorized, useSessionStore } from '../src/stores/session'
import type { Router } from 'vue-router'

const ME = {
  authenticated: true,
  username: 'cmendres',
  roles: ['auditor'],
  csrf_token: 'csrf',
}
const SEASON = { id: 1, name: '2026', xmas_date: '2026-12-25' }

beforeEach(() => {
  setActivePinia(createPinia())
  mocks.get.mockReset()
  mocks.post.mockReset()
  mocks.patch.mockReset()
})

function authenticated() {
  mocks.get.mockImplementation((path: string) => {
    if (path.includes('/auth/me')) return Promise.resolve(ME)
    if (path.includes('/seasons/current')) return Promise.resolve(SEASON)
    return Promise.reject(new Error(`unexpected GET ${path}`))
  })
}

function unauthenticated() {
  mocks.get.mockImplementation(() =>
    Promise.resolve({
      authenticated: false,
      username: null,
      roles: [],
      csrf_token: '',
    }),
  )
}

describe('router map', () => {
  it('contains every §7 area and audit sub-route', () => {
    const paths = routes.map((route) => route.path)
    expect(paths).toEqual(
      expect.arrayContaining([
        '/',
        '/login',
        '/registry',
        '/registry/sponsors',
        '/registry/sponsors/:id',
        '/registry/families',
        '/registry/families/:id',
        '/registry/families/:familyId/children/:childId',
        '/registry/children',
        '/registry/children/:id',
        '/audit/:rest(.*)*',
        '/match',
        '/generate',
        '/stats',
        '/clarify',
        '/clarify/:familyId',
        '/jobs',
        '/jobs/:id',
        '/admin',
      ]),
    )
    expect(
      paths.filter((path) => path === '/acquire' || path === '/screen'),
    ).toEqual(['/acquire', '/screen'])
  })

  it('redirects the old acquire and screen addresses to the registry', async () => {
    authenticated()
    const router = createAppRouter()
    await router.push('/acquire')
    expect(router.currentRoute.value.path).toBe('/registry')
    await router.push('/screen')
    expect(router.currentRoute.value.path).toBe('/registry')
  })

  it('renders the registry landing at /registry', async () => {
    authenticated()
    const router = createAppRouter()
    await router.push('/registry')
    expect(router.currentRoute.value.name).toBe('registry')
    expect(router.currentRoute.value.path).toBe('/registry')
  })

  it('redirects old /audit addresses to /registry and keeps the query', async () => {
    authenticated()
    const router = createAppRouter()

    await router.push('/audit')
    expect(router.currentRoute.value.path).toBe('/registry')

    await router.push('/audit/sponsors/42?status=audited&q=ada')
    expect(router.currentRoute.value.path).toBe('/registry/sponsors/42')
    expect(router.currentRoute.value.query.status).toBe('audited')
    expect(router.currentRoute.value.query.q).toBe('ada')
  })

  it('redirects the old manual matching address to the match page', async () => {
    authenticated()
    const router = createAppRouter()
    await router.push('/match/manual?sponsor_id=42')
    expect(router.currentRoute.value.path).toBe('/match')
    expect(router.currentRoute.value.query.sponsor_id).toBe('42')
  })

  it('redirects unauthenticated users to /login with a redirect', async () => {
    unauthenticated()
    const router = createAppRouter()
    await router.push('/registry/sponsors')
    expect(router.currentRoute.value.path).toBe('/login')
    expect(router.currentRoute.value.query.redirect).toBe('/registry/sponsors')
  })

  it('allows /login without a session', async () => {
    unauthenticated()
    const router = createAppRouter()
    await router.push('/login')
    expect(router.currentRoute.value.path).toBe('/login')
  })

  it('bounces an authenticated user away from /login', async () => {
    authenticated()
    const router = createAppRouter()
    await router.push('/login')
    expect(router.currentRoute.value.path).toBe('/')
  })

  it('keeps an authenticated user on the requested route', async () => {
    authenticated()
    const router = createAppRouter()
    await router.push('/registry/children')
    expect(router.currentRoute.value.path).toBe('/registry/children')
  })

  it('redirects non-admins away from /admin', async () => {
    authenticated()
    const router = createAppRouter()
    await router.push('/admin')
    expect(router.currentRoute.value.path).toBe('/')
  })

  it('keeps a framed view framed while it navigates', async () => {
    authenticated()
    const router = createAppRouter()
    await router.push('/jobs/7?embed=1')
    expect(router.currentRoute.value.query.embed).toBe('1')

    await router.push('/jobs')
    expect(router.currentRoute.value.path).toBe('/jobs')
    expect(router.currentRoute.value.query.embed).toBe('1')
  })

  it('blocks navigation while a form is dirty unless confirmed', async () => {
    authenticated()
    const router = createAppRouter()
    await router.push('/registry/sponsors')
    setDirty(true)

    const confirm = vi.fn(() => false)
    vi.stubGlobal('confirm', confirm)
    await router.push('/registry/families')
    expect(router.currentRoute.value.path).toBe('/registry/sponsors')
    expect(confirm).toHaveBeenCalledOnce()
    expect(formDirty.value).toBe(true)

    confirm.mockReturnValue(true)
    await router.push('/registry/families')
    expect(router.currentRoute.value.path).toBe('/registry/families')
    expect(formDirty.value).toBe(false)
  })
})

describe('session expiry handling', () => {
  it('explains the bounce and keeps the page for after re-login', async () => {
    authenticated()
    const router = createAppRouter()
    await router.push('/jobs/7')
    const session = useSessionStore()
    expect(session.authenticated).toBe(true)

    // The cookie died server-side while the page stayed open.
    unauthenticated()
    handleUnauthorized(router, '/api/v1/jobs/7')

    await vi.waitFor(() =>
      expect(router.currentRoute.value.path).toBe('/login'),
    )
    expect(router.currentRoute.value.query.redirect).toBe('/jobs/7')
    expect(session.loginError).toEqual({
      status: 401,
      message: 'Your session expired — sign in again.',
    })
    expect(session.authenticated).toBe(false)
  })

  it('stays silent for an anonymous /auth/me probe', () => {
    const push = vi.fn()
    const router = {
      currentRoute: {
        value: { path: '/registry', fullPath: '/registry' },
      },
      push,
    } as unknown as Router
    const session = useSessionStore()

    handleUnauthorized(router, '/api/v1/auth/me')

    expect(session.loginError).toBeNull()
    expect(push).toHaveBeenCalledWith({
      path: '/login',
      query: { redirect: '/registry' },
    })
  })

  it('does not navigate or wipe errors while already on /login', async () => {
    unauthenticated()
    const router = createAppRouter()
    await router.push('/login')
    const session = useSessionStore()
    session.loginError = { status: 401, message: 'Code is not valid.' }

    handleUnauthorized(router, '/api/v1/auth/verify-code')

    expect(router.currentRoute.value.fullPath).toBe('/login')
    expect(session.loginError).toEqual({
      status: 401,
      message: 'Code is not valid.',
    })
  })
})
