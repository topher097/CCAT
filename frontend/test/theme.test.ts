import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import App from '../src/App.vue'
import type { Schemas } from '../src/api/client'
import { useSessionStore } from '../src/stores/session'
import { useThemeStore } from '../src/stores/theme'
import { bodyOf, jsonResponse, mockRoutes, mountRouted } from './helpers'

/** matchMedia mock with a switchable OS preference. */
function mockMatchMedia(dark: boolean) {
  const listeners = new Set<() => void>()
  const mql = {
    matches: dark,
    media: '(prefers-color-scheme: dark)',
    addEventListener: (_type: string, listener: () => void) =>
      listeners.add(listener),
    removeEventListener: (_type: string, listener: () => void) =>
      listeners.delete(listener),
  }
  vi.stubGlobal('matchMedia', vi.fn(() => mql))
  return { mql, listeners }
}

const ME = {
  username: 'coordinator',
  roles: ['coordinator'],
  csrf_token: 'csrf',
}

function signIn(theme?: string): void {
  useSessionStore().me = {
    ...ME,
    ...(theme ? { theme } : {}),
  } as Schemas['MeView']
}

function isThemePatch(init: RequestInit): boolean {
  return init.method === 'PATCH'
}

beforeEach(() => {
  setActivePinia(createPinia())
  delete document.documentElement.dataset.theme
})

describe('theme store', () => {
  it('defaults to system and follows the OS setting live', () => {
    const { mql, listeners } = mockMatchMedia(true)
    const store = useThemeStore()

    expect(store.theme).toBe('system')
    store.init()
    expect(document.documentElement.dataset.theme).toBe('dark')

    mql.matches = false
    for (const listener of listeners) listener()
    expect(document.documentElement.dataset.theme).toBe('light')
  })

  it('applies dark and saves it for a signed-in user', async () => {
    mockMatchMedia(false)
    signIn()
    const fetchMock = mockRoutes([
      (url, init) =>
        url === '/api/v1/auth/me' && isThemePatch(init)
          ? jsonResponse(200, ME)
          : undefined,
    ])
    const store = useThemeStore()

    store.setTheme('dark')

    expect(store.theme).toBe('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled())
    const call = fetchMock.mock.calls.find(([, init]) =>
      isThemePatch(init ?? {}),
    )
    expect(call?.[0]).toBe('/api/v1/auth/me')
    expect(bodyOf(call as unknown[])).toEqual({ theme: 'dark' })
  })

  it('never calls the API while signed out', async () => {
    mockMatchMedia(false)
    const fetchMock = mockRoutes([])

    useThemeStore().setTheme('light')

    await flushPromises()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('adopts the saved session theme without persisting it', async () => {
    mockMatchMedia(false)
    signIn('dark')
    const fetchMock = mockRoutes([])
    const store = useThemeStore()

    store.syncFromSession()

    expect(store.theme).toBe('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
    await flushPromises()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('ignores an unknown saved value', () => {
    mockMatchMedia(false)
    signIn('sepia')
    const store = useThemeStore()

    store.syncFromSession()

    expect(store.theme).toBe('system')
  })
})

describe('theme picker', () => {
  it('renders in the header and switches the theme', async () => {
    mockMatchMedia(false)
    const fetchMock = mockRoutes([
      (url, init) =>
        url === '/api/v1/auth/me' && isThemePatch(init)
          ? jsonResponse(200, ME)
          : undefined,
    ])
    const { wrapper } = await mountRouted(App, {
      path: '/',
      setup: () => {
        signIn()
        useSessionStore().season = {
          id: 1,
          name: '2026',
          xmas_date: '2026-12-25',
        }
      },
    })
    await flushPromises()

    const select = wrapper.get('select[aria-label="Theme"]')
    expect((select.element as HTMLSelectElement).value).toBe('system')

    await select.setValue('dark')

    expect(useThemeStore().theme).toBe('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled())
  })
})
