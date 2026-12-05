import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import AdminView from '../src/views/AdminView.vue'
import App from '../src/App.vue'
import { useSessionStore } from '../src/stores/session'
import { formDirty } from '../src/composables/useDirtyGuard'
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

  it('renders the role-permission overview from the API response', async () => {
    const permissions = [
      { role: 'read_only', features: ['View registry, seasons, and artifacts'] },
      {
        role: 'admin',
        features: [
          'View registry, seasons, and artifacts',
          'Send sponsor packet emails',
        ],
      },
    ]
    const fetchMock = mockRoutes([
      (url) =>
        url.endsWith('/api/v1/roles/permissions')
          ? jsonResponse(200, permissions)
          : undefined,
      (url) =>
        url.endsWith('/api/v1/users') ? jsonResponse(200, USERS) : undefined,
    ])
    const { wrapper } = await mountRouted(AdminView, {
      path: '/admin',
      setup: () => asRole(['admin']),
    })
    await flushPromises()

    const overview = wrapper.get('[data-testid="admin-permissions"]')
    expect(overview.text()).toContain('read only')
    expect(overview.text()).toContain('Send sponsor packet emails')
    expect(
      fetchMock.mock.calls.some((entry) =>
        String(entry[0]).endsWith('/api/v1/roles/permissions'),
      ),
    ).toBe(true)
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
    const active = row.get('[data-testid="admin-active-toggle"]')
    await active.setValue(false)
    await row.get('button').trigger('click')
    await flushPromises()

    const call = fetchMock.mock.calls.find((entry) =>
      String(entry[0]).endsWith('/api/v1/users/2'),
    )
    expect(bodyOf(call!)).toEqual({
      username: 'lmboswell2',
      active: false,
      roles: ['auditor', 'coordinator', 'admin'],
      dev_no_password: true,
    })
  })

  it('patches dev_no_password from the dev checkbox', async () => {
    const updated = { ...USERS[0], dev_no_password: false }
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
    const dev = row.get('[data-testid="admin-dev-toggle"]')
    expect((dev.element as HTMLInputElement).checked).toBe(true)
    await dev.setValue(false)
    await row.get('button').trigger('click')
    await flushPromises()

    const call = fetchMock.mock.calls.find(
      (entry) =>
        String(entry[0]).endsWith('/api/v1/users/2') &&
        String((entry[1] as RequestInit).method) === 'PATCH',
    )
    expect(bodyOf(call!).dev_no_password).toBe(false)
  })

  it('hides inactive accounts by default and shows them when toggled', async () => {
    mockRoutes([
      (url) =>
        url.endsWith('/api/v1/users') ? jsonResponse(200, USERS) : undefined,
    ])
    const { wrapper } = await mountRouted(AdminView, {
      path: '/admin',
      setup: () => asRole(['admin']),
    })
    await flushPromises()

    const table = wrapper.get('[data-testid="admin-users"]').text()
    expect(table).toContain('lmboswell')
    expect(table).not.toContain('inactive@example.com')
    await wrapper.get('[data-testid="admin-show-inactive"]').setValue(true)
    expect(wrapper.get('[data-testid="admin-users"]').text()).toContain(
      'inactive@example.com',
    )
  })

  it('deletes only inactive accounts after confirmation', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const fetchMock = mockRoutes([
      (url, init) =>
        url.endsWith('/api/v1/users/4') && String(init.method) === 'DELETE'
          ? jsonResponse(204, undefined)
          : undefined,
      (url) =>
        url.endsWith('/api/v1/users') ? jsonResponse(200, USERS) : undefined,
    ])
    const { wrapper } = await mountRouted(AdminView, {
      path: '/admin',
      setup: () => asRole(['admin']),
    })
    await flushPromises()
    await wrapper.get('[data-testid="admin-show-inactive"]').setValue(true)

    const rows = wrapper.findAll('[data-testid="admin-users"] tbody tr')
    expect(rows[0].find('[data-testid="admin-delete"]').exists()).toBe(false)
    const row = rows[1]
    expect(row.text()).toContain('inactive')

    await row.get('[data-testid="admin-delete"]').trigger('click')
    await flushPromises()

    expect(confirm).toHaveBeenCalledWith('Delete inactive?')
    const call = fetchMock.mock.calls.find(
      (entry) =>
        String(entry[0]).endsWith('/api/v1/users/4') &&
        String((entry[1] as RequestInit).method) === 'DELETE',
    )
    expect(call).toBeTruthy()
    expect(wrapper.text()).not.toContain('inactive@example.com')
  })

  it('marks a row unsaved while its draft differs and clears it after save', async () => {
    const updated = { ...USERS[0], username: 'lmboswell2' }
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
    expect(row.find('[data-testid="admin-dirty"]').exists()).toBe(false)

    await row.get('[data-testid="admin-username"]').setValue('lmboswell2')
    await flushPromises()
    expect(row.find('[data-testid="admin-dirty"]').exists()).toBe(true)
    expect(formDirty.value).toBe(true)

    await row.get('button').trigger('click')
    await flushPromises()
    expect(row.find('[data-testid="admin-dirty"]').exists()).toBe(false)
    expect(formDirty.value).toBe(false)

    const call = fetchMock.mock.calls.find(
      (entry) =>
        String(entry[0]).endsWith('/api/v1/users/2') &&
        String((entry[1] as RequestInit).method) === 'PATCH',
    )
    expect(bodyOf(call!).username).toBe('lmboswell2')
  })

  it('blocks a browser unload only while a row is dirty', async () => {
    mockRoutes([
      (url) =>
        url.endsWith('/api/v1/users') ? jsonResponse(200, USERS) : undefined,
    ])
    const { wrapper } = await mountRouted(AdminView, {
      path: '/admin',
      setup: () => asRole(['admin']),
    })
    await flushPromises()

    const clean = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(clean)
    expect(clean.defaultPrevented).toBe(false)

    await wrapper.get('[data-testid="admin-username"]').setValue('lmboswell2')
    await flushPromises()
    const dirty = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(dirty)
    expect(dirty.defaultPrevented).toBe(true)
  })
})
