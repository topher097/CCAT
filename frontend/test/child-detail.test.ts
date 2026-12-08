import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises } from '@vue/test-utils'

import ChildDetailView from '../src/views/ChildDetailView.vue'
import { useSessionStore } from '../src/stores/session'
import { bodyOf, jsonResponse, mockRoutes, mountRouted } from './helpers'

function childDetail(assigned: boolean) {
  return {
    entity: 'child',
    key: 'c1',
    row: {
      zite_record_id: 'c1',
      family_id: 1,
      first_name: 'Kid',
      status: 'new',
      ignore: false,
      ...(assigned ? { assigned_sponsor_id: 47 } : {}),
    },
    baseline: {},
    submissions: [],
    status: 'new',
    row_version: 3,
    last_updated_by: null,
    last_updated_at: null,
    audited_at: null,
    diagnostics: {},
  }
}

function seedSeason(roles: string[] = ['coordinator']): void {
  const session = useSessionStore()
  session.season = { id: 1, name: '2026', xmas_date: '2026-12-25' }
  session.me = { username: 'coordinator', roles, csrf_token: 'csrf' }
}

beforeEach(() => setActivePinia(createPinia()))

describe('child detail', () => {
  it('shows the sponsor and unmatches the child after a warning', async () => {
    // Calls: the editor and the view load, the dialog fetches the fresh
    // version, then the editor remount and the view reload after success.
    let detailCalls = 0
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/children/c1')
          ? (() => {
              detailCalls += 1
              return jsonResponse(200, childDetail(detailCalls <= 3))
            })()
          : url.includes('/manual-match/release')
            ? jsonResponse(200, { released: ['c1'] })
            : undefined,
    ])
    const { wrapper } = await mountRouted(ChildDetailView, {
      path: '/registry/children/c1',
      setup: seedSeason,
    })
    await flushPromises()

    const card = wrapper.get('[data-testid="child-sponsor"]')
    expect(card.get('[data-testid="child-sponsor-link"]').text()).toBe(
      'Sponsor 47',
    )

    await wrapper.get('[data-testid="unmatch-child"]').trigger('click')
    await flushPromises()

    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('Unmatch from sponsor')
    expect(dialog.text()).toContain('info sheet')
    expect(dialog.text()).toContain('cannot be reversed automatically')
    expect(detailCalls).toBe(3)

    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    const releaseCall = fetchMock.mock.calls.find(([url]) =>
      String(url).includes('/manual-match/release'),
    )
    expect(bodyOf(releaseCall!)).toEqual({
      child_ids: ['c1'],
      expected_versions: { 'child:c1': 3 },
      confirm: true,
      nullify_sheets: true,
    })
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="unmatch-notice"]').text()).toContain(
      'unmatched',
    )
    const refreshed = wrapper.get('[data-testid="child-sponsor"]')
    expect(refreshed.find('[data-testid="unmatch-child"]').exists()).toBe(false)
    expect(refreshed.text()).toContain('not matched to a sponsor')
  })

  it('hides the unmatch action from roles below coordinator', async () => {
    mockRoutes([
      (url) =>
        url.includes('/children/c1')
          ? jsonResponse(200, childDetail(true))
          : undefined,
    ])
    const { wrapper } = await mountRouted(ChildDetailView, {
      path: '/registry/children/c1',
      setup: () => seedSeason(['auditor']),
    })
    await flushPromises()

    const card = wrapper.get('[data-testid="child-sponsor"]')
    expect(card.get('[data-testid="child-sponsor-link"]').text()).toBe(
      'Sponsor 47',
    )
    expect(card.find('[data-testid="unmatch-child"]').exists()).toBe(false)
  })
})
