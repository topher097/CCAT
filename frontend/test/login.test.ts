import { beforeEach, describe, expect, it } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import LoginView from '../src/views/LoginView.vue'
import { useSessionStore } from '../src/stores/session'
import { bodyOf, jsonResponse, mockRoutes, mountRouted } from './helpers'

const ME = {
  authenticated: true,
  username: 'cmendres',
  roles: ['coordinator'],
  csrf_token: 'csrf-123',
}
const SEASON = { id: 1, name: '2026', xmas_date: '2026-12-25' }

beforeEach(() => setActivePinia(createPinia()))

describe('login view', () => {
  it('renders the dev username form when the API is in dev mode', async () => {
    mockRoutes([
      (url) =>
        url.endsWith('/auth/mode')
          ? jsonResponse(200, { auth_mode: 'dev' })
          : undefined,
    ])
    const { wrapper } = await mountRouted(LoginView, { path: '/' })
    await flushPromises()

    expect(wrapper.find('input[name="username"]').exists()).toBe(true)
    expect(wrapper.find('input[name="email"]').exists()).toBe(false)
  })

  it('walks email → code and signs in with remember', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.endsWith('/auth/mode')
          ? jsonResponse(200, { auth_mode: 'otp' })
          : undefined,
      (url) =>
        url.endsWith('/auth/request-code')
          ? jsonResponse(204, null)
          : undefined,
      (url) =>
        url.endsWith('/auth/verify-code')
          ? jsonResponse(204, null)
          : undefined,
      (url) => (url.includes('/auth/me') ? jsonResponse(200, ME) : undefined),
      (url) =>
        url.includes('/seasons/current')
          ? jsonResponse(200, SEASON)
          : undefined,
    ])
    const { wrapper, router } = await mountRouted(LoginView, { path: '/' })
    await flushPromises()

    expect(wrapper.find('input[name="username"]').exists()).toBe(false)
    const email = wrapper.get('input[name="email"]')
    expect(email.attributes('autocomplete')).toBe('email')
    await email.setValue('cmendres@example.com')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    const code = wrapper.get('input[name="code"]')
    expect(code.attributes('autocomplete')).toBe('one-time-code')
    expect(wrapper.text()).toContain('cmendres@example.com')
    await code.setValue('123456')
    await wrapper.get('input[name="remember"]').setValue(true)
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(bodyOf(fetchMock.mock.calls[1]!)).toEqual({
      email: 'cmendres@example.com',
    })
    expect(bodyOf(fetchMock.mock.calls[2]!)).toEqual({
      email: 'cmendres@example.com',
      code: '123456',
      remember: true,
    })
    expect(useSessionStore().authenticated).toBe(true)
    expect(router.currentRoute.value.path).toBe('/')
  })

  it('renders the 403 allowlist message verbatim and stays on step 1', async () => {
    const message =
      'This email is not allowed. Contact coppercountryangeltree@gmail.com.'
    mockRoutes([
      (url) =>
        url.endsWith('/auth/mode')
          ? jsonResponse(200, { auth_mode: 'otp' })
          : undefined,
      (url) =>
        url.endsWith('/auth/request-code')
          ? jsonResponse(403, {
              detail: { code: 'email_not_authorized', message },
            })
          : undefined,
    ])
    const { wrapper } = await mountRouted(LoginView, { path: '/' })
    await flushPromises()

    await wrapper.get('input[name="email"]').setValue('stranger@example.com')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    const error = wrapper.get('[data-testid="login-error"]')
    expect(error.attributes('role')).toBe('alert')
    expect(error.text()).toContain('coppercountryangeltree@gmail.com')
    expect(wrapper.find('input[name="code"]').exists()).toBe(false)
  })

  it('reports an invalid code without leaving step 2', async () => {
    mockRoutes([
      (url) =>
        url.endsWith('/auth/mode')
          ? jsonResponse(200, { auth_mode: 'otp' })
          : undefined,
      (url) =>
        url.endsWith('/auth/request-code')
          ? jsonResponse(204, null)
          : undefined,
      (url) =>
        url.endsWith('/auth/verify-code')
          ? jsonResponse(401, {
              detail: { code: 'invalid_code', message: 'Code is not valid.' },
            })
          : undefined,
    ])
    const { wrapper } = await mountRouted(LoginView, { path: '/' })
    await flushPromises()

    await wrapper.get('input[name="email"]').setValue('cmendres@example.com')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('input[name="code"]').setValue('000000')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(wrapper.get('[data-testid="login-error"]').text()).toContain(
      'Code is not valid.',
    )
    expect(wrapper.find('input[name="code"]').exists()).toBe(true)
    expect(useSessionStore().authenticated).toBe(false)
  })

  it('keeps the code digits-only and gates sign-in on six digits', async () => {
    mockRoutes([
      (url) =>
        url.endsWith('/auth/mode')
          ? jsonResponse(200, { auth_mode: 'otp' })
          : undefined,
      (url) =>
        url.endsWith('/auth/request-code')
          ? jsonResponse(204, null)
          : undefined,
    ])
    const { wrapper } = await mountRouted(LoginView, { path: '/' })
    await flushPromises()

    await wrapper.get('input[name="email"]').setValue('cmendres@example.com')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    const code = wrapper.get('input[name="code"]')
    await code.setValue('12ab34-5678')
    expect((code.element as HTMLInputElement).value).toBe('123456')

    const submit = wrapper.get('form button[type="submit"]')
    await code.setValue('12345')
    expect(submit.attributes('disabled')).toBeDefined()
    await code.setValue('123456')
    expect(submit.attributes('disabled')).toBeUndefined()
  })

  it('returns to the email step and clears the error on change email', async () => {
    mockRoutes([
      (url) =>
        url.endsWith('/auth/mode')
          ? jsonResponse(200, { auth_mode: 'otp' })
          : undefined,
      (url) =>
        url.endsWith('/auth/request-code')
          ? jsonResponse(204, null)
          : undefined,
      (url) =>
        url.endsWith('/auth/verify-code')
          ? jsonResponse(401, {
              detail: { code: 'invalid_code', message: 'Code is not valid.' },
            })
          : undefined,
    ])
    const { wrapper } = await mountRouted(LoginView, { path: '/' })
    await flushPromises()

    await wrapper.get('input[name="email"]').setValue('cmendres@example.com')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await wrapper.get('input[name="code"]').setValue('000000')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('[data-testid="login-error"]').exists()).toBe(true)

    const change = wrapper
      .findAll('button')
      .find((button) => button.text().includes('Use a different email'))
    await change!.trigger('click')

    expect(wrapper.find('input[name="email"]').exists()).toBe(true)
    expect(wrapper.find('input[name="code"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="login-error"]').exists()).toBe(false)
  })

  it('sanitizes the post-login redirect target', async () => {
    const cases: Array<[string, string]> = [
      ['https://evil.com', '/'],
      ['//evil.com', '/'],
      ['/jobs/7', '/jobs/7'],
    ]
    for (const [target, expected] of cases) {
      mockRoutes([
        (url) =>
          url.endsWith('/auth/mode')
            ? jsonResponse(200, { auth_mode: 'otp' })
            : undefined,
        (url) =>
          url.endsWith('/auth/request-code')
            ? jsonResponse(204, null)
            : undefined,
        (url) =>
          url.endsWith('/auth/verify-code')
            ? jsonResponse(204, null)
            : undefined,
        (url) => (url.includes('/auth/me') ? jsonResponse(200, ME) : undefined),
        (url) =>
          url.includes('/seasons/current')
            ? jsonResponse(200, SEASON)
            : undefined,
      ])
      const { wrapper, router } = await mountRouted(LoginView, {
        path: `/login?redirect=${encodeURIComponent(target)}`,
      })
      await flushPromises()

      await wrapper.get('input[name="email"]').setValue('cmendres@example.com')
      await wrapper.get('form').trigger('submit')
      await flushPromises()
      await wrapper.get('input[name="code"]').setValue('123456')
      await wrapper.get('form').trigger('submit')
      await flushPromises()

      expect(router.currentRoute.value.path).toBe(expected)
    }
  })
})
