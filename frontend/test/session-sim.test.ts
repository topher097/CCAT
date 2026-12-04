import { beforeEach, describe, expect, it } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import App from '../src/App.vue'
import { api } from '../src/api/client'
import { useSessionStore } from '../src/stores/session'
import { setSimulatedRoles } from '../src/stores/simulatedRoles'
import { jsonResponse, mockRoutes, mountRouted } from './helpers'

function withMe(roles: string[]): void {
  const session = useSessionStore()
  session.season = { id: 1, name: '2026', xmas_date: '2026-12-25' }
  session.me = { username: 'u', roles, csrf_token: 'csrf' }
}

beforeEach(() => {
  setActivePinia(createPinia())
  setSimulatedRoles([])
})

describe('role simulation', () => {
  it('keeps real roles but answers hasRole from the simulated set', () => {
    const session = useSessionStore()
    session.me = { username: 'u', roles: ['admin'], csrf_token: 'csrf' }

    expect(session.simulating).toBe(false)
    expect(session.hasRole('admin')).toBe(true)

    setSimulatedRoles(['read_only'])
    expect(session.simulating).toBe(true)
    expect(session.roles).toEqual(['admin']) // real roles stay visible
    expect(session.hasRole('admin')).toBe(false)
    expect(session.hasRole('read_only')).toBe(true)

    session.setSimulatedRoles(['auditor'])
    expect(session.hasRole('read_only')).toBe(false)
    expect(session.hasRole('auditor')).toBe(true)
  })

  it('drops admin and unknown roles from the simulated set', () => {
    const session = useSessionStore()
    session.setSimulatedRoles(['admin', 'coordinator', 'nonsense'])
    expect(session.simulatedRoles).toEqual(['coordinator'])
  })

  it('clears the simulation on clear()', () => {
    const session = useSessionStore()
    session.me = { username: 'u', roles: ['admin'], csrf_token: 'csrf' }
    session.toggleSimulatedRole('read_only')
    expect(session.simulating).toBe(true)

    session.clear()
    expect(session.simulating).toBe(false)
  })

  it('blocks writes while simulating read-only but never auth', async () => {
    setSimulatedRoles(['read_only'])
    const fetchMock = mockRoutes([() => jsonResponse(204, null)])

    await expect(
      api.post('/api/v1/seasons/2026/children/c1', { name: 'x' }),
    ).rejects.toMatchObject({
      code: 'simulated_read_only',
      message: 'Simulating read-only: write blocked',
    })
    expect(fetchMock).not.toHaveBeenCalled()

    // Login/logout stay reachable so the admin can get back in.
    await expect(api.post('/api/v1/auth/logout')).resolves.toBeUndefined()
    await expect(api.get('/api/v1/seasons/current')).resolves.toBeUndefined()
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('allows writes while simulating an auditor or coordinator', async () => {
    setSimulatedRoles(['auditor'])
    const fetchMock = mockRoutes([() => jsonResponse(204, null)])
    await expect(api.post('/api/v1/x')).resolves.toBeUndefined()
    expect(fetchMock).toHaveBeenCalledOnce()
  })

  it('does not guard writes when no simulation is active', async () => {
    const fetchMock = mockRoutes([() => jsonResponse(204, null)])
    await expect(api.post('/api/v1/x')).resolves.toBeUndefined()
    expect(fetchMock).toHaveBeenCalledOnce()
  })

  it('shows the simulator only to real admins', async () => {
    mockRoutes([])
    const admin = await mountRouted(App, {
      path: '/',
      setup: () => withMe(['admin']),
    })
    await flushPromises()
    expect(
      admin.wrapper.find('[data-testid="role-simulator"]').exists(),
    ).toBe(true)
    expect(admin.wrapper.find('[data-testid="simulating-badge"]').exists()).toBe(
      false,
    )

    setActivePinia(createPinia())
    const coordinator = await mountRouted(App, {
      path: '/',
      setup: () => withMe(['coordinator']),
    })
    await flushPromises()
    expect(
      coordinator.wrapper.find('[data-testid="role-simulator"]').exists(),
    ).toBe(false)
  })

  it('marks the header while simulating', async () => {
    mockRoutes([])
    const { wrapper } = await mountRouted(App, {
      path: '/',
      setup: () => {
        withMe(['admin'])
        useSessionStore().toggleSimulatedRole('read_only')
      },
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="simulating-badge"]').exists()).toBe(true)
  })
})
