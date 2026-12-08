import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises } from '@vue/test-utils'

import FamilyDetailView from '../src/views/FamilyDetailView.vue'
import { useSessionStore } from '../src/stores/session'
import { bodyOf, jsonResponse, mockRoutes, mountRouted } from './helpers'

function childDetail() {
  return {
    entity: 'child',
    key: 'c1',
    row: {
      zite_record_id: 'c1',
      family_id: 1,
      first_name: 'Kid',
      status: 'new',
      ignore: false,
      assigned_sponsor_id: 47,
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

function familyDetail() {
  return {
    entity: 'family',
    key: '1',
    row: { family_id: 1, first_name: 'One', status: 'new', ignore: false },
    baseline: {},
    submissions: [],
    status: 'new',
    row_version: 1,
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

describe('family detail', () => {
  it('lists the children with their angel id and family child count', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/children?')
          ? jsonResponse(200, {
              items: [
                {
                  zite_record_id: 'c1',
                  family_id: 1,
                  first_name: 'Kid',
                  angel_id: '2B',
                  family_child_count: 4,
                  status: 'new',
                },
              ],
              total: 1,
              page: 1,
              page_size: 200,
            })
          : url.includes('/families/1')
            ? jsonResponse(200, familyDetail())
            : undefined,
    ])
    const { wrapper } = await mountRouted(FamilyDetailView, {
      path: '/registry/families/1',
      setup: seedSeason,
    })
    await flushPromises()

    // The family id is an exact filter, not a search substring.
    const requested = String(fetchMock.mock.calls.at(-1)?.[0])
    expect(requested).toContain('family_id=1')
    expect(requested).not.toContain('q=')

    const card = wrapper.get('[data-testid="family-children"]')
    const headers = card.findAll('th').map((cell) => cell.text())
    expect(headers).toContain('Angel ID')
    expect(headers).toContain('Children in family')

    const cells = card
      .findAll('tbody tr')[0]!
      .findAll('td')
      .map((cell) => cell.text())
    expect(cells).toContain('2B')
    expect(cells).toContain('4')
  })

  it('names the sponsor of a matched child and links to the sponsor page', async () => {
    mockRoutes([
      (url) =>
        url.includes('/children?')
          ? jsonResponse(200, {
              items: [
                {
                  zite_record_id: 'c1',
                  family_id: 1,
                  first_name: 'Kid',
                  angel_id: '2B',
                  family_child_count: 4,
                  status: 'new',
                  assigned_sponsor_id: 47,
                  assigned_sponsor_name: 'Peyton Pakkala',
                },
                {
                  zite_record_id: 'c2',
                  family_id: 1,
                  first_name: 'Other',
                  angel_id: '2C',
                  family_child_count: 4,
                  status: 'new',
                },
              ],
              total: 2,
              page: 1,
              page_size: 200,
            })
          : url.includes('/families/1')
            ? jsonResponse(200, familyDetail())
            : undefined,
    ])
    const { wrapper } = await mountRouted(FamilyDetailView, {
      path: '/registry/families/1',
      setup: seedSeason,
    })
    await flushPromises()

    const rows = wrapper.get('[data-testid="family-children"]').findAll('tbody tr')
    const sponsored = rows[0]!.get('[data-testid="family-child-sponsored"]')
    expect(sponsored.classes()).toContain('check-ok')
    expect(sponsored.text()).toBe('matched')
    const link = rows[0]!.get('[data-testid="family-child-sponsor-link"]')
    expect(link.text()).toBe('Peyton Pakkala')

    const targets = wrapper
      .findAllComponents({ name: 'RouterLinkStub' })
      .map((row) => row.props('to'))
    expect(targets).toContain('/registry/sponsors/47')

    const unmatched = rows[1]!.get('[data-testid="family-child-sponsored"]')
    expect(unmatched.classes()).toContain('check-unchecked')
    expect(unmatched.text()).toBe('unmatched')
    expect(
      rows[1]!.find('[data-testid="family-child-sponsor-link"]').exists(),
    ).toBe(false)
    expect(rows[0]!.find('[data-testid="unmatch-child"]').exists()).toBe(true)
    expect(rows[1]!.find('[data-testid="unmatch-child"]').exists()).toBe(false)
  })

  it('warns, then unmatches the child and refreshes the table', async () => {
    let childrenCalls = 0
    const fetchMock = mockRoutes([
      (url) => {
        if (url.includes('/children?')) {
          childrenCalls += 1
          const item = {
            zite_record_id: 'c1',
            family_id: 1,
            first_name: 'Kid',
            angel_id: '2B',
            family_child_count: 4,
            status: 'new',
            ...(childrenCalls === 1
              ? { assigned_sponsor_id: 47, assigned_sponsor_name: 'Peyton Pakkala' }
              : {}),
          }
          return jsonResponse(200, {
            items: [item],
            total: 1,
            page: 1,
            page_size: 200,
          })
        }
        return url.includes('/children/c1')
          ? jsonResponse(200, childDetail())
          : url.includes('/manual-match/release')
            ? jsonResponse(200, { released: ['c1'] })
            : url.includes('/families/1')
              ? jsonResponse(200, familyDetail())
              : undefined
      },
    ])
    const { wrapper } = await mountRouted(FamilyDetailView, {
      path: '/registry/families/1',
      setup: seedSeason,
    })
    await flushPromises()

    await wrapper.get('[data-testid="unmatch-child"]').trigger('click')
    await flushPromises()

    // The fresh row version comes from the child's own detail at dialog open.
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes('/children/c1')),
    ).toBe(true)
    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('Unmatch from sponsor')
    expect(dialog.text()).toContain('info sheet')
    expect(dialog.text()).toContain('cannot be reversed automatically')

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
    expect(childrenCalls).toBe(2)
    const sponsored = wrapper
      .get('[data-testid="family-children"]')
      .findAll('tbody tr')[0]!
    expect(sponsored.get('[data-testid="family-child-sponsored"]').text()).toBe(
      'unmatched',
    )
    expect(wrapper.get('[data-testid="unmatch-notice"]').text()).toContain(
      'unmatched',
    )
  })

  it('keeps the dialog open and shows the server refusal when unmatch fails', async () => {
    mockRoutes([
      (url) =>
        url.includes('/children?')
          ? jsonResponse(200, {
              items: [
                {
                  zite_record_id: 'c1',
                  family_id: 1,
                  first_name: 'Kid',
                  status: 'new',
                  assigned_sponsor_id: 47,
                },
              ],
              total: 1,
              page: 1,
              page_size: 200,
            })
          : url.includes('/children/c1')
            ? jsonResponse(200, childDetail())
            : url.includes('/manual-match/release')
              ? jsonResponse(409, {
                  detail: {
                    code: 'packets_dispatched',
                    message: "Sponsor 47's packets are already dispatched.",
                  },
                })
              : url.includes('/families/1')
                ? jsonResponse(200, familyDetail())
                : undefined,
    ])
    const { wrapper } = await mountRouted(FamilyDetailView, {
      path: '/registry/families/1',
      setup: seedSeason,
    })
    await flushPromises()

    await wrapper.get('[data-testid="unmatch-child"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="unmatch-error"]').text()).toContain(
      "packets are already dispatched",
    )
    expect(wrapper.find('[data-testid="unmatch-notice"]').exists()).toBe(false)
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
  })

  it('hides the unmatch action from roles below coordinator', async () => {
    mockRoutes([
      (url) =>
        url.includes('/children?')
          ? jsonResponse(200, {
              items: [
                {
                  zite_record_id: 'c1',
                  family_id: 1,
                  first_name: 'Kid',
                  status: 'new',
                  assigned_sponsor_id: 47,
                  assigned_sponsor_name: 'Peyton Pakkala',
                },
              ],
              total: 1,
              page: 1,
              page_size: 200,
            })
          : url.includes('/families/1')
            ? jsonResponse(200, familyDetail())
            : undefined,
    ])
    const { wrapper } = await mountRouted(FamilyDetailView, {
      path: '/registry/families/1',
      setup: () => seedSeason(['auditor']),
    })
    await flushPromises()

    expect(
      wrapper.find('[data-testid="family-child-sponsored"]').classes(),
    ).toContain('check-ok')
    expect(wrapper.find('[data-testid="unmatch-child"]').exists()).toBe(false)
  })
})
