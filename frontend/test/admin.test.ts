import { beforeEach, describe, expect, it } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import AdminView from '../src/views/AdminView.vue'
import App from '../src/App.vue'
import { useSessionStore } from '../src/stores/session'
import { bodyOf, jsonResponse, mockRoutes, mountRouted } from './helpers'

const USERS = [
  {
    id: 2,
    username: 'lmboswell',
    email: 'lmboswell@example.com',
    last_login_at: '2026-11-20T15:04:05Z',
    active: true,
    roles: ['auditor', 'coordinator'],
    dev_no_password: true,
  },
  {
    id: 4,
    username: 'inactive',
    email: 'inactive@example.com',
    last_login_at: null,
    active: false,
    roles: ['read_only'],
    dev_no_password: false,
  },
]

function asRole(roles: string[]): void {
  useSessionStore().me = {
    username: roles.includes('admin') ? 'cmendres' : 'lmboswell',
    roles,
    csrf_token: 'csrf',
  }
}

beforeEach(() => setActivePinia(createPinia()))

describe('admin users', () => {
  it('is role gated: non-admins see an explicit refusal and no request', async () => {
    const fetchMock = mockRoutes([])
    const { wrapper } = await mountRouted(AdminView, {
      path: '/admin',
      setup: () => asRole(['auditor']),
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="admin-forbidden"]').exists()).toBe(true)
    expect(fetchMock.mock.calls).toHaveLength(0)
  })

  it('hides the admin nav entry for non-admins', async () => {
    mockRoutes([])
    const { wrapper } = await mountRouted(App, {
      path: '/',
      setup: () => asRole(['auditor']),
    })
    await flushPromises()
    const links = wrapper.findAll('nav a')
    expect(links.some((link) => link.text().includes('Admin'))).toBe(false)
  })

  it('lists users and creates a new account', async () => {
    const fresh = {
      id: 3,
      username: 'newbie',
      email: 'newbie@example.com',
      last_login_at: null,
      active: true,
      roles: ['auditor'],
      dev_no_password: false,
    }
    const fetchMock = mockRoutes([
      (url, init) =>
        url.endsWith('/api/v1/users') && String(init.method) === 'POST'
          ? jsonResponse(201, fresh)
          : undefined,
      (url) =>
        url.endsWith('/api/v1/users') ? jsonResponse(200, USERS) : undefined,
    ])
    const { wrapper } = await mountRouted(AdminView, {
      path: '/admin',
      setup: () => asRole(['admin']),
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="admin-users"]').text()).toContain(
      'lmboswell',
    )

    const form = wrapper.get('form')
    await form.get('input[name="username"]').setValue('newbie')
    await form.get('input[name="email"]').setValue('newbie@example.com')
    await form.get('input[value="auditor"]').setValue(true)
    await form.trigger('submit')
    await flushPromises()

    const call = fetchMock.mock.calls.find(
      (entry) =>
        String(entry[0]).endsWith('/api/v1/users') &&
        String((entry[1] as RequestInit).method) === 'POST',
    )
    expect(bodyOf(call!)).toEqual({
      username: 'newbie',
      email: 'newbie@example.com',
      roles: ['auditor'],
      active: true,
    })
    expect(wrapper.text()).toContain('Created newbie.')
    expect(
      wrapper.findAll('[data-testid="admin-email"]').at(-1)!.text(),
    ).toBe('newbie@example.com')
    expect(
      wrapper.findAll('[data-testid="admin-last-login"]').at(-1)!.text(),
    ).toBe('—')
  })

  it('patches roles and active state for an existing account', async () => {
    const updated = {
      ...USERS[0],
      active: false,
      roles: ['auditor', 'coordinator', 'admin'],
    }
    const fetchMock = mockRoutes([
      (url, init) =>
        url.endsWith('/api/v1/users/2') && String(init.method) === 'PATCH'
          ? jsonResponse(200, updated)
          : undefined,
      (url) =>
        url.endsWith('/api/v1/users') ? jsonResponse(200, USERS) : undefined,
    ])
    const { wrapper } = await mountRouted(AdminView, {
      path: '/admin',
      setup: () => asRole(['admin']),
    })
    await flushPromises()

    const row = wrapper.get('[data-testid="admin-users"] tbody tr')
    const email = row.get('[data-testid="admin-email"]')
    expect(email.text()).toBe('lmboswell@example.com')
    const username = row.get('[data-testid="admin-username"]')
    expect((username.element as HTMLInputElement).value).toBe('lmboswell')
    expect(row.get('[data-testid="admin-last-login"]').text()).not.toBe('—')
    await username.setValue('lmboswell2')
    await row.find('input[value="admin"]').setValue(true)
    const active = row.findAll('input[type="checkbox"]').at(-1)
    await active!.setValue(false)
    await row.get('button').trigger('click')
    await flushPromises()

    const call = fetchMock.mock.calls.find((entry) =>
      String(entry[0]).endsWith('/api/v1/users/2'),
    )
    expect(bodyOf(call!)).toEqual({
      username: 'lmboswell2',
      active: false,
      roles: ['auditor', 'coordinator', 'admin'],
    })
  })

  it('hides inactive accounts while the show-inactive toggle is off', async () => {
    mockRoutes([
      (url) =>
        url.endsWith('/api/v1/users') ? jsonResponse(200, USERS) : undefined,
    ])
    const { wrapper } = await mountRouted(AdminView, {
      path: '/admin',
      setup: () => asRole(['admin']),
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="admin-users"]').text()).toContain(
      'inactive',
    )
    await wrapper.get('[data-testid="admin-show-inactive"]').setValue(false)
    expect(wrapper.get('[data-testid="admin-users"]').text()).not.toContain(
      'inactive@example.com',
    )
    await wrapper.get('[data-testid="admin-show-inactive"]').setValue(true)
    expect(wrapper.get('[data-testid="admin-users"]').text()).toContain(
      'inactive@example.com',
    )
  })
})
