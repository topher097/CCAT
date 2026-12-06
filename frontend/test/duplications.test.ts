import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises } from '@vue/test-utils'

import DuplicationListView from '../src/views/DuplicationListView.vue'
import DuplicationDetailView from '../src/views/DuplicationDetailView.vue'
import { useSessionStore } from '../src/stores/session'
import { ENTITY_FIELDS } from '../src/utils/format'
import { bodyOf, jsonResponse, mockRoutes, mountRouted } from './helpers'

const GROUPS = [
  {
    id: 'g1',
    sheet: 'duplicates',
    entity: 'child',
    kind: 'duplicate_submission',
    group_key: 'key-1',
    member_count: 2,
    decided_count: 0,
    survivor_count: 2,
    released_count: 0,
    status: 'pending',
    survivor_record_id: 'r1',
    conflict_columns: ['first_name'],
    created: '2026-11-18T10:00:00Z',
  },
  {
    id: 'g2',
    sheet: 'duplicates',
    entity: 'family',
    kind: 'duplicate_submission',
    group_key: 'key-2',
    member_count: 3,
    decided_count: 3,
    survivor_count: 1,
    released_count: 1,
    status: 'resolved',
    survivor_record_id: 'r9',
    conflict_columns: [],
    created: null,
  },
]

function member(overrides: Record<string, unknown> = {}) {
  const base = {
    zite_record_id: 'r1',
    created: '2026-11-18T10:00:00Z',
    survivor: true,
    conflict_columns: ['first_name'],
    conflict_details: 'first_name: Ann vs Anne',
    raw: { first_name: 'Ann', dob: '2018-01-01' },
    screened: {
      zite_record_id: 'r1',
      first_name: 'Ann',
      status: 'new',
      row_version: 3,
      family_id: 5,
    },
    decision: null,
    assigned_id: null,
    decided_by: null,
    decided_at: null,
    row_version: 3,
    state: 'surviving',
    row_key: 'r1',
    row_status: 'new',
    children: [],
  }
  const merged = { ...base, ...overrides }
  if (!('state' in overrides)) {
    if (merged.decision === 'ignore') merged.state = 'discarded'
    else if (merged.decision === 'not_duplicate') merged.state = 'released'
    else merged.state = 'surviving'
  }
  if (!('row_key' in overrides)) {
    merged.row_key = String(merged.zite_record_id)
  }
  return merged
}

function detail(
  members: unknown[] = [member()],
  overrides: Record<string, unknown> = {},
) {
  const survivorCount = (members as { decision: string | null }[]).filter(
    (m) => m.decision === null,
  ).length
  return {
    id: 'g1',
    sheet: 'duplicates',
    entity: 'child',
    group_key: 'key-1',
    status: 'pending',
    members,
    survivor_count: survivorCount,
    children: [],
    ...overrides,
  }
}

function seedSeason() {
  const session = useSessionStore()
  session.season = { id: 1, name: '2026', xmas_date: '2026-12-25' }
  session.me = {
    username: 'lmboswell',
    roles: ['auditor'],
    csrf_token: 't',
  }
}

beforeEach(() => setActivePinia(createPinia()))

describe('duplication list', () => {
  it('renders one row per group and links to the detail', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications?')
          ? jsonResponse(200, {
              items: GROUPS,
              total: 2,
              page: 1,
              page_size: 50,
            })
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationListView, {
      path: '/registry/duplications',
      setup: seedSeason,
    })
    await flushPromises()

    const rows = wrapper.findAll('tbody tr')
    expect(rows).toHaveLength(2)
    expect(rows[0]!.text()).toContain('key-1')
    expect(rows[0]!.text()).toContain('pending')
    expect(rows[0]!.text()).toContain('first_name')
    expect(rows[0]!.text()).toContain('2 survivors')
    expect(rows[1]!.text()).toContain('resolved')
    expect(rows[1]!.text()).toContain('1 survivor')
    expect(rows[1]!.text()).toContain('1 released member still needs its own audit')
    const groupLink = wrapper
      .findAllComponents({ name: 'RouterLinkStub' })
      .find((link) => link.text() === 'key-1')
    expect(groupLink!.props('to')).toBe('/registry/duplications/g1')
    expect(wrapper.get('[data-testid="list-page"]').text()).toContain(
      'Page 1 of 1',
    )
  })

  it('pages through the groups with the previous/next buttons', async () => {
    const fetchMock = mockRoutes([
      (url) => {
        if (!url.includes('/duplications?')) return undefined
        const page = Number(new URL(url, 'http://x').searchParams.get('page'))
        return jsonResponse(200, {
          items: GROUPS,
          total: 120,
          page,
          page_size: 50,
        })
      },
    ])
    const { wrapper } = await mountRouted(DuplicationListView, {
      path: '/registry/duplications',
      setup: seedSeason,
    })
    await flushPromises()

    const next = wrapper
      .findAll('button')
      .find((button) => button.text() === 'Next')
    expect(next!.attributes('disabled')).toBeUndefined()
    await next!.trigger('click')
    await flushPromises()

    expect(String(fetchMock.mock.calls.at(-1)?.[0])).toContain('page=2')
    expect(wrapper.get('[data-testid="list-page"]').text()).toContain(
      'Page 2 of 3',
    )
  })
})

describe('duplication detail', () => {
  it('renders one row per field and one column per submission', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail([
                member(),
                member({
                  zite_record_id: 'r2',
                  survivor: false,
                  raw: { first_name: 'Anne', email: 'anne@example.org' },
                  screened: null,
                }),
              ]),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    // Rows are fields; columns are the raw submissions plus the current one.
    const rows = wrapper.findAll('tbody tr')
    expect(rows.map((row) => row.attributes('data-field'))).toEqual([
      'first_name',
      'dob',
      'email',
    ])
    const headers = wrapper.findAll('thead th')
    expect(headers).toHaveLength(4)
    expect(headers[1]!.text()).toContain('r1')
    expect(headers[2]!.text()).toContain('r2')
    expect(headers[3]!.text()).toContain('Current (editable)')
    // Two undecided members still need an adjudication.
    expect(wrapper.get('[data-testid="mark-audited"]').text()).toBe(
      'Mark audited',
    )

    // The conflicting field shows both raw values and is marked.
    const conflict = wrapper.get('[data-field="first_name"]')
    expect(conflict.text()).toContain('Ann')
    expect(conflict.text()).toContain('Anne')
    expect(conflict.text()).toContain('conflict')
    expect(conflict.classes()).toContain('diff-changed')
    // A field one submission leaves blank does not conflict.
    const dob = wrapper.get('[data-field="dob"]')
    expect(dob.classes()).not.toContain('diff-changed')
    expect(dob.text()).not.toContain('conflict')
    // The current column holds the screened value.
    const current = wrapper.get('input[name="first_name"]')
    expect((current.element as HTMLInputElement).value).toBe('Ann')
    // Two checkboxes per submission, in the column header.
    expect(wrapper.findAll('thead input[type="checkbox"]')).toHaveLength(4)
  })

  it('holds a not_duplicate decision until the page is saved', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/members/r1'))
          return jsonResponse(
            200,
            detail([
              member({
                decision: 'not_duplicate',
                assigned_id: '1B',
                decided_by: 'cmendres',
              }),
            ]),
          )
        if (url.includes('/duplications/g1')) return jsonResponse(200, detail())
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    await wrapper.get('[data-testid="not-duplicate"]').setValue(true)
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    // The toggle is a pending edit: nothing is posted yet.
    expect(
      fetchMock.mock.calls.some(
        (call) => (call[1] as RequestInit).method === 'POST',
      ),
    ).toBe(false)
    expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(true)
    expect(
      (wrapper.get('[data-testid="not-duplicate"]').element as HTMLInputElement)
        .checked,
    ).toBe(true)

    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()

    const post = fetchMock.mock.calls.find(
      (call) => (call[1] as RequestInit).method === 'POST',
    )
    expect(String(post![0])).toBe(
      '/api/v1/seasons/2026/duplications/g1/members/r1',
    )
    expect(bodyOf(post as unknown[])).toEqual({
      decision: 'not_duplicate',
      confirm: true,
      expected_version: 3,
    })
    expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="decision-notice"]').text()).toContain(
      'Saved',
    )
  })

  it('deselects a saved not_duplicate by queueing a clear decision', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/members/r1'))
          return jsonResponse(200, detail([member({ decision: null })]))
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            detail([
              member({
                decision: 'not_duplicate',
                assigned_id: '1B',
                decided_by: 'cmendres',
              }),
            ]),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    // The checkbox reflects the stored decision and starts unchecked-pending.
    const box = wrapper.get('[data-testid="not-duplicate"]')
    await box.setValue(false)
    await flushPromises()

    // Clicking the stored decision queues a clear (checked -> unchecked).
    expect(
      (wrapper.get('[data-testid="not-duplicate"]').element as HTMLInputElement)
        .checked,
    ).toBe(false)
    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()

    const post = fetchMock.mock.calls.find(
      (call) => (call[1] as RequestInit).method === 'POST',
    )
    expect(bodyOf(post as unknown[])).toEqual({
      decision: 'clear',
      confirm: true,
      expected_version: 3,
    })
  })

  it('confirms before giving a family member a new family, and holds it pending', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail([member({ zite_record_id: 'f1', row_key: '10' })], {
                entity: 'family',
              }),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    // The family split asks first; nothing is pending until it is confirmed.
    await wrapper.get('[data-testid="not-duplicate"]').setValue(true)
    expect(wrapper.find('[data-testid="confirm"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(false)

    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('new family number')
    await dialog.findAll('button')[0]!.trigger('click') // Cancel
    expect(wrapper.find('[data-testid="confirm"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(false)

    await wrapper.get('[data-testid="not-duplicate"]').setValue(true)
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(true)
    expect(
      (wrapper.get('[data-testid="not-duplicate"]').element as HTMLInputElement)
        .checked,
    ).toBe(true)
    expect(
      fetchMock.mock.calls.some(
        (call) => (call[1] as RequestInit).method === 'POST',
      ),
    ).toBe(false)
  })

  it('un-ignores a stored ignore without a dialog and posts clear', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/members/r1'))
          return jsonResponse(200, detail([member({ decision: null })]))
        if (url.includes('/duplications/g1'))
          return jsonResponse(200, detail([member({ decision: 'ignore' })]))
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    await wrapper.get('[data-testid="ignore"]').setValue(false)
    await flushPromises()

    // No dialog: the click clears the stored ignore straight away.
    expect(wrapper.find('[data-testid="confirm"]').exists()).toBe(false)
    expect(
      (wrapper.get('[data-testid="ignore"]').element as HTMLInputElement)
        .checked,
    ).toBe(false)
    expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(true)

    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()

    const post = fetchMock.mock.calls.find(
      (call) => (call[1] as RequestInit).method === 'POST',
    )
    expect(bodyOf(post as unknown[])).toEqual({
      decision: 'clear',
      confirm: true,
      expected_version: 3,
    })
  })

  it('un-checks a stored not_duplicate on a two-member family group and posts clear', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/members/f2'))
          return jsonResponse(
            200,
            detail([
              member({ zite_record_id: 'f1', row_key: '10' }),
              member({
                zite_record_id: 'f2',
                survivor: false,
                row_key: '20',
                decision: null,
              }),
            ], { entity: 'family' }),
          )
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            detail(
              [
                member({ zite_record_id: 'f1', row_key: '10' }),
                member({
                  zite_record_id: 'f2',
                  survivor: false,
                  decision: 'not_duplicate',
                  assigned_id: '20',
                  row_key: '20',
                }),
              ],
              { entity: 'family' },
            ),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const f2 = wrapper.get('th[data-member="f2"]')
    expect(
      (f2.get('[data-testid="not-duplicate"]').element as HTMLInputElement)
        .checked,
    ).toBe(true)

    await f2.get('[data-testid="not-duplicate"]').setValue(false)
    await flushPromises()

    // A stored decision un-checks directly, without the split dialog.
    expect(wrapper.find('[data-testid="confirm"]').exists()).toBe(false)
    expect(
      (f2.get('[data-testid="not-duplicate"]').element as HTMLInputElement)
        .checked,
    ).toBe(false)
    expect(f2.find('[data-testid="pending-decision"]').exists()).toBe(true)

    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()

    const post = fetchMock.mock.calls.find(
      (call) => (call[1] as RequestInit).method === 'POST',
    )
    expect(String(post![0])).toBe(
      '/api/v1/seasons/2026/duplications/g1/members/f2',
    )
    expect(bodyOf(post as unknown[])).toEqual({
      decision: 'clear',
      confirm: true,
      expected_version: 3,
    })
  })

  it('confirms before giving a child member its own angel, and holds it pending', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(200, detail([member({ zite_record_id: 'c1' })]))
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    // The child release asks first; nothing is pending until it is confirmed.
    await wrapper.get('[data-testid="not-duplicate"]').setValue(true)
    expect(wrapper.find('[data-testid="confirm"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(false)

    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('angel letter')
    await dialog.findAll('button')[0]!.trigger('click') // Cancel
    expect(wrapper.find('[data-testid="confirm"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(false)

    await wrapper.get('[data-testid="not-duplicate"]').setValue(true)
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(true)
    expect(
      fetchMock.mock.calls.some(
        (call) => (call[1] as RequestInit).method === 'POST',
      ),
    ).toBe(false)
  })

  it('confirms before releasing a sponsor member, and holds it pending', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail(
                [
                  member({
                    zite_record_id: 's1',
                    row_key: '10',
                    screened: {
                      zite_record_id: 's1',
                      sponsor_id: 10,
                      first_name: 'Ann',
                      status: 'new',
                    },
                  }),
                ],
                {
                  entity: 'sponsor',
                  current_row_key: '10',
                  current: { first_name: 'Ann' },
                },
              ),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    await wrapper.get('[data-testid="not-duplicate"]').setValue(true)
    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('sponsor id')
    expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(false)

    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(true)
  })

  it('un-checks a stored not_duplicate on a child member without a dialog and posts clear', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/members/c1'))
          return jsonResponse(
            200,
            detail([member({ zite_record_id: 'c1', decision: null })]),
          )
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            detail([
              member({
                zite_record_id: 'c1',
                decision: 'not_duplicate',
                assigned_id: '1A',
              }),
            ]),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const box = wrapper.get('[data-testid="not-duplicate"]')
    expect((box.element as HTMLInputElement).checked).toBe(true)

    await box.setValue(false)
    await flushPromises()

    // A stored decision un-checks directly, without the release dialog.
    expect(wrapper.find('[data-testid="confirm"]').exists()).toBe(false)
    expect(
      (wrapper.get('[data-testid="not-duplicate"]').element as HTMLInputElement)
        .checked,
    ).toBe(false)
    expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(true)

    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()

    const post = fetchMock.mock.calls.find(
      (call) => (call[1] as RequestInit).method === 'POST',
    )
    expect(String(post![0])).toBe(
      '/api/v1/seasons/2026/duplications/g1/members/c1',
    )
    expect(bodyOf(post as unknown[])).toEqual({
      decision: 'clear',
      confirm: true,
      expected_version: 3,
    })
  })

  it('disables ignore for a child already matched to a sponsor', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail([
                member(),
                member({
                  zite_record_id: 'r2',
                  survivor: false,
                  screened: {
                    zite_record_id: 'r2',
                    first_name: 'Anne',
                    status: 'new',
                    assigned_sponsor_id: 7,
                  },
                }),
              ]),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const unmatched = wrapper.get('th[data-member="r1"] [data-testid="ignore"]')
    expect(unmatched.attributes('disabled')).toBeUndefined()

    const matched = wrapper.get('th[data-member="r2"] [data-testid="ignore"]')
    expect(matched.attributes('disabled')).toBeDefined()
    expect(matched.attributes('title')).toContain('sponsor 7')
  })

  it('confirms ignore before holding it, and saves nothing on cancel', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/members/r1'))
          return jsonResponse(200, detail([member({ decision: 'ignore' })]))
        if (url.includes('/duplications/g1')) return jsonResponse(200, detail())
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    await wrapper.get('[data-testid="ignore"]').setValue(true)
    expect(wrapper.find('[data-testid="confirm"]').exists()).toBe(true)

    const dialog = wrapper.get('[role="dialog"]')
    await dialog.findAll('button')[0]!.trigger('click') // Cancel
    expect(wrapper.find('[data-testid="confirm"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(false)
    expect(
      fetchMock.mock.calls.some(
        (call) => (call[1] as RequestInit).method === 'POST',
      ),
    ).toBe(false)

    await wrapper.get('[data-testid="ignore"]').setValue(true)
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(true)

    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()

    const post = fetchMock.mock.calls.find(
      (call) => (call[1] as RequestInit).method === 'POST',
    )
    expect(bodyOf(post as unknown[])).toEqual({
      decision: 'ignore',
      confirm: true,
      expected_version: 3,
    })
    expect(
      (wrapper.get('[data-testid="ignore"]').element as HTMLInputElement)
        .checked,
    ).toBe(true)
  })

  it('marks a two-member group resolved when the only other member is decided', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/audit'))
          return jsonResponse(
            200,
            detail(
              [
                member({ zite_record_id: 'r1', survivor: true }),
                member({
                  zite_record_id: 'r2',
                  survivor: false,
                  decision: 'not_duplicate',
                  assigned_id: '1B',
                  state: 'released',
                  row_key: 'r2',
                  raw: { first_name: 'Anne' },
                  screened: null,
                }),
              ],
              {
                status: 'resolved',
                audited_at: '2026-11-20T10:00:00Z',
              },
            ),
          )
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            // The API derives "resolved" from the single undecided member
            // before any state row exists; only audited_at marks recorded.
            detail(
              [
                member({ zite_record_id: 'r1', survivor: true }),
                member({
                  zite_record_id: 'r2',
                  survivor: false,
                  decision: 'not_duplicate',
                  assigned_id: '1B',
                  state: 'released',
                  row_key: 'r2',
                  raw: { first_name: 'Anne' },
                  screened: null,
                }),
              ],
              { status: 'resolved' },
            ),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const markAudited = wrapper.get('[data-testid="mark-audited"]')
    const markResolved = wrapper.get('[data-testid="mark-resolved"]')
    expect(markAudited.text()).toBe('Mark audited')
    expect(markAudited.attributes('title')).toContain(
      'Mark resolved finalizes it as stored',
    )
    expect(markResolved.text()).toBe('Mark resolved')
    expect(markResolved.attributes('title')).toContain(
      'Every other submission is decided',
    )
    // Not recorded yet: the Current column stays available while pending.
    expect(wrapper.get('[data-testid="save"]').text()).toBe('Save current values')
    expect(wrapper.get('thead').text()).toContain('Current (editable)')
    expect(wrapper.find('input[name="first_name"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="sponsor-pick"]').exists()).toBe(false)

    await markResolved.trigger('click')
    await flushPromises()

    const post = fetchMock.mock.calls.find(
      (call) =>
        (call[1] as RequestInit).method === 'POST' &&
        String(call[0]).endsWith('/audit'),
    )
    expect(String(post![0])).toBe('/api/v1/seasons/2026/duplications/g1/audit')
    expect(bodyOf(post as unknown[])).toEqual({ expected_version: 3 })
    expect(bodyOf(post as unknown[])).not.toHaveProperty('values')
    expect(wrapper.get('[data-testid="decision-notice"]').text()).toBe(
      'Duplication resolved.',
    )
    expect(wrapper.get('thead').text()).not.toContain('Current (editable)')
    expect(wrapper.find('[data-testid="mark-audited"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="mark-resolved"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="undo-audit"]').exists()).toBe(false)
  })

  it('lets an admin undo a resolved adjudication', async () => {
    const rows = [
      member({ zite_record_id: 'r1', survivor: true }),
      member({
        zite_record_id: 'r2',
        survivor: false,
        decision: 'not_duplicate',
        assigned_id: '1B',
        state: 'released',
        row_key: 'r2',
        raw: { first_name: 'Anne' },
        screened: null,
      }),
    ]
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/audit'))
          return jsonResponse(
            200,
            detail(rows, {
              status: 'resolved',
              audited_at: '2026-11-20T10:00:00Z',
            }),
          )
        if (init.method === 'POST' && url.endsWith('/unaudit'))
          return jsonResponse(200, detail(rows, { status: 'resolved' }))
        if (url.includes('/duplications/g1'))
          return jsonResponse(200, detail(rows))
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: () => {
        seedSeason()
        const session = useSessionStore()
        session.me = {
          username: 'cmendres',
          roles: ['admin', 'coordinator', 'auditor'],
          csrf_token: 't',
        }
      },
    })
    await flushPromises()

    await wrapper.get('[data-testid="mark-resolved"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="mark-audited"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="mark-resolved"]').exists()).toBe(false)
    expect(wrapper.get('thead').text()).not.toContain('Current (editable)')
    expect(wrapper.get('[data-testid="decision-notice"]').text()).toBe(
      'Duplication resolved.',
    )
    const undo = wrapper.get('[data-testid="undo-audit"]')
    expect(undo.text()).toBe('Undo resolve')
    expect(undo.attributes('title')).toBe(
      'Undo the resolve: the entry returns to new and the group re-enters the queue.',
    )

    await undo.trigger('click')
    await flushPromises()

    expect(
      fetchMock.mock.calls.some(
        (call) =>
          (call[1] as RequestInit).method === 'POST' &&
          String(call[0]).endsWith('/unaudit'),
      ),
    ).toBe(true)
    expect(wrapper.get('[data-testid="decision-notice"]').text()).toBe(
      'Resolve undone.',
    )
    expect(wrapper.get('[data-testid="mark-audited"]').text()).toBe(
      'Mark audited',
    )
    expect(wrapper.get('[data-testid="mark-resolved"]').text()).toBe(
      'Mark resolved',
    )
    // Undo removes the state row, so the group is pending again.
    expect(wrapper.get('thead').text()).toContain('Current (editable)')
  })

  it('keeps the current column for a single-member group', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(200, detail())
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="mark-audited"]').text()).toBe(
      'Mark audited',
    )
    expect(wrapper.find('[data-testid="mark-resolved"]').exists()).toBe(false)
    expect(wrapper.get('thead').text()).toContain('Current (editable)')
    expect(wrapper.find('input[name="first_name"]').exists()).toBe(true)
  })

  it('keeps the current column while a pending decision changes the survivor', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail([
                member({ zite_record_id: 'r1', survivor: true }),
                member({
                  zite_record_id: 'r2',
                  survivor: false,
                  raw: { first_name: 'Anne' },
                  screened: null,
                }),
              ]),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const release = wrapper.get(
      'th[data-member="r1"] [data-testid="not-duplicate"]',
    )
    await release.setValue(true)
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    // Pending, not recorded: the column and its inputs stay available.
    expect(wrapper.get('thead').text()).toContain('Current (editable)')
    expect(wrapper.find('input[name="first_name"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="mark-audited"]').text()).toBe(
      'Mark audited',
    )
    expect(wrapper.find('[data-testid="mark-resolved"]').exists()).toBe(true)
    expect(
      fetchMock.mock.calls.some(
        (call) => (call[1] as RequestInit).method === 'POST',
      ),
    ).toBe(false)

    await release.setValue(false)
    await flushPromises()

    expect(wrapper.get('thead').text()).toContain('Current (editable)')
    expect(wrapper.find('input[name="first_name"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="mark-audited"]').text()).toBe(
      'Mark audited',
    )
    expect(wrapper.find('[data-testid="mark-resolved"]').exists()).toBe(false)
  })

  it('opens a blocker dialog and posts nothing when two members are undecided', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail([
                member({ zite_record_id: 'r1', survivor: true }),
                member({
                  zite_record_id: 'r2',
                  survivor: false,
                  raw: { first_name: 'Anne' },
                  screened: null,
                }),
              ]),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    expect(
      wrapper.get('[data-testid="mark-audited"]').attributes('disabled'),
    ).toBeUndefined()

    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await flushPromises()

    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('This group cannot be audited yet')
    expect(dialog.text()).toContain(
      '2 submissions are still undecided — this group has more than one surviving entry',
    )
    expect(
      fetchMock.mock.calls.some(
        (call) => (call[1] as RequestInit).method === 'POST',
      ),
    ).toBe(false)

    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  })

  it('labels each member state and marks the flagged one as suggested survivor', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail([
                member({ zite_record_id: 'r1', survivor: true }),
                member({
                  zite_record_id: 'r2',
                  survivor: false,
                  decision: 'not_duplicate',
                  assigned_id: '1B',
                  state: 'released',
                  row_key: 'r2',
                  raw: { first_name: 'Anne' },
                  screened: { zite_record_id: 'r2', first_name: 'Anne', status: 'new' },
                }),
                member({
                  zite_record_id: 'r3',
                  survivor: false,
                  decision: 'ignore',
                  state: 'discarded',
                  row_key: 'r3',
                  raw: { first_name: 'Anna' },
                  screened: null,
                }),
              ]),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const states = wrapper.findAll('[data-testid="member-state"]')
    expect(states.map((el) => el.text())).toEqual([
      'surviving entry',
      'released — its own entry now',
      'discarded',
    ])

    const suggested = wrapper.findAll('[data-testid="suggested-survivor"]')
    expect(suggested).toHaveLength(1)
    expect(suggested[0]!.text()).toBe('suggested survivor')
    expect(suggested[0]!.attributes('data-member')).toBe('r1')
  })

  it('keeps both decisions on the flagged member, including ignore', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail([
                member({ zite_record_id: 'r1', survivor: true }),
                member({
                  zite_record_id: 'r2',
                  survivor: false,
                  decision: 'ignore',
                  state: 'discarded',
                  row_key: 'r2',
                }),
              ]),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const r1Header = wrapper.find('th[data-member="r1"]')
    expect(r1Header!.find('[data-testid="not-duplicate"]').exists()).toBe(true)
    expect(r1Header!.find('[data-testid="ignore"]').exists()).toBe(true)

    await r1Header!.find('[data-testid="ignore"]').setValue(true)
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    expect(
      (r1Header!.find('[data-testid="ignore"]').element as HTMLInputElement)
        .checked,
    ).toBe(true)
    expect(r1Header!.find('[data-testid="pending-decision"]').exists()).toBe(
      true,
    )
    expect(
      fetchMock.mock.calls.some(
        (call) => (call[1] as RequestInit).method === 'POST',
      ),
    ).toBe(false)
  })

  it('Save and mark audited carries the current values on the dialog confirm', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/audit'))
          return jsonResponse(
            200,
            detail(
              [
                member({ zite_record_id: 'r1', survivor: true }),
                member({
                  zite_record_id: 'r2',
                  survivor: false,
                  decision: 'not_duplicate',
                  assigned_id: '1B',
                  state: 'released',
                  row_key: 'r2',
                }),
              ],
              {
                status: 'audited',
                audited_at: '2026-11-20T10:00:00Z',
              },
            ),
          )
        if (init.method === 'POST' && url.endsWith('/members/r2'))
          return jsonResponse(
            200,
            detail([
              member({ zite_record_id: 'r1', survivor: true }),
              member({
                zite_record_id: 'r2',
                survivor: false,
                decision: 'not_duplicate',
                assigned_id: '1B',
                state: 'released',
                row_key: 'r2',
              }),
            ]),
          )
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            detail([
              member({ zite_record_id: 'r1', survivor: true }),
              member({
                zite_record_id: 'r2',
                survivor: false,
                decision: 'ignore',
                state: 'discarded',
                row_key: 'r2',
              }),
            ]),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    // r2 starts discarded; toggle it to released so there is still one survivor.
    const r2Header = wrapper.find('th[data-member="r2"]')
    await r2Header!.find('[data-testid="not-duplicate"]').setValue(true)
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    // One pending decision, but nothing recorded: the column is still there.
    expect(wrapper.get('thead').text()).toContain('Current (editable)')
    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await flushPromises()

    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('Unsaved changes')
    expect(dialog.text()).toContain('records the group audited')
    expect(dialog.text()).toContain('finalizes the surviving entry as stored')
    expect(dialog.text()).toContain('Save and mark audited')
    expect(dialog.text()).toContain('Mark resolved without saving')

    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    const posts = fetchMock.mock.calls.filter(
      (call) => (call[1] as RequestInit).method === 'POST',
    )
    expect(posts.map((call) => String(call[0]))).toEqual([
      '/api/v1/seasons/2026/duplications/g1/members/r2',
      '/api/v1/seasons/2026/duplications/g1/audit',
    ])
    expect(bodyOf(posts[0] as unknown[])).toEqual({
      decision: 'not_duplicate',
      confirm: true,
      expected_version: 3,
    })
    expect(bodyOf(posts[1] as unknown[])).toMatchObject({
      values: { first_name: 'Ann' },
      expected_version: 3,
    })
    expect(wrapper.get('[data-testid="decision-notice"]').text()).toBe(
      'Duplication marked audited.',
    )
    // Values carried: recorded audited keeps the legacy read-only column.
    expect(wrapper.get('thead').text()).toContain('Current (editable)')
    expect(wrapper.get('[data-testid="mark-audited"]').text()).toBe('Re-audit')
  })

  it('Mark resolved without saving sends pending decisions, then audits without values', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/audit'))
          return jsonResponse(
            200,
            detail(
              [
                member({ zite_record_id: 'r1', survivor: true }),
                member({
                  zite_record_id: 'r2',
                  survivor: false,
                  decision: 'not_duplicate',
                  assigned_id: '1B',
                  state: 'released',
                  row_key: 'r2',
                }),
              ],
              {
                status: 'resolved',
                audited_at: '2026-11-20T10:00:00Z',
              },
            ),
          )
        if (init.method === 'POST' && url.endsWith('/members/r2'))
          return jsonResponse(
            200,
            detail([
              member({ zite_record_id: 'r1', survivor: true }),
              member({
                zite_record_id: 'r2',
                survivor: false,
                decision: 'not_duplicate',
                assigned_id: '1B',
                state: 'released',
                row_key: 'r2',
              }),
            ]),
          )
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            detail([
              member({ zite_record_id: 'r1', survivor: true }),
              member({
                zite_record_id: 'r2',
                survivor: false,
                decision: 'ignore',
                state: 'discarded',
                row_key: 'r2',
              }),
            ]),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const r2Header = wrapper.find('th[data-member="r2"]')
    await r2Header!.find('[data-testid="not-duplicate"]').setValue(true)
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await flushPromises()

    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('Save and mark audited')
    expect(dialog.text()).toContain('Mark resolved without saving')
    await wrapper.get('[data-testid="alternate"]').trigger('click')
    await flushPromises()

    const posts = fetchMock.mock.calls.filter(
      (call) => (call[1] as RequestInit).method === 'POST',
    )
    expect(posts.map((call) => String(call[0]))).toEqual([
      '/api/v1/seasons/2026/duplications/g1/members/r2',
      '/api/v1/seasons/2026/duplications/g1/audit',
    ])
    const auditBody = bodyOf(posts[1] as unknown[])
    expect(auditBody).not.toHaveProperty('values')
    expect(auditBody).toEqual({ expected_version: 3 })
    expect(wrapper.get('[data-testid="decision-notice"]').text()).toBe(
      'Duplication resolved.',
    )
    expect(wrapper.get('thead').text()).not.toContain('Current (editable)')
    expect(wrapper.find('[data-testid="mark-audited"]').exists()).toBe(false)
  })

  it('shows a released member label and a link to its own row', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail([
                member({ zite_record_id: 'r1', survivor: true }),
                member({
                  zite_record_id: 'r2',
                  survivor: false,
                  decision: 'not_duplicate',
                  assigned_id: '1B',
                  state: 'released',
                  row_key: 'r2',
                  row_status: 'new',
                  raw: { first_name: 'Anne' },
                  screened: { zite_record_id: 'r2', first_name: 'Anne', status: 'new' },
                }),
              ]),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const r2Header = wrapper.find('th[data-member="r2"]')
    expect(r2Header!.text()).toContain('released — its own entry now')
    const link = r2Header!.findComponent({ name: 'RouterLinkStub' })
    expect(link.text()).toBe('Open its own row — still needs its own audit')
    expect(link.props('to')).toBe('/registry/children/r2')
  })

  it('asks what to do with unsaved decisions before resolving the group', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/audit'))
          return jsonResponse(
            200,
            detail(
              [
                member({ zite_record_id: 'r1', survivor: true }),
                member({
                  zite_record_id: 'r2',
                  survivor: false,
                  decision: 'not_duplicate',
                  assigned_id: '1B',
                  state: 'released',
                  row_key: 'r2',
                }),
              ],
              {
                status: 'resolved',
                audited_at: '2026-11-20T10:00:00Z',
              },
            ),
          )
        if (init.method === 'POST' && url.endsWith('/members/r2'))
          return jsonResponse(
            200,
            detail([
              member({ zite_record_id: 'r1', survivor: true }),
              member({
                zite_record_id: 'r2',
                survivor: false,
                decision: 'not_duplicate',
                assigned_id: '1B',
                state: 'released',
                row_key: 'r2',
              }),
            ]),
          )
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            detail([
              member({ zite_record_id: 'r1', survivor: true }),
              member({
                zite_record_id: 'r2',
                survivor: false,
                decision: 'ignore',
                state: 'discarded',
                row_key: 'r2',
              }),
            ]),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const r2Header = wrapper.find('th[data-member="r2"]')
    await r2Header!.find('[data-testid="not-duplicate"]').setValue(true)
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    expect(
      wrapper.get('[data-testid="mark-audited"]').attributes('disabled'),
    ).toBeUndefined()

    // Cancel changes nothing.
    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    expect(wrapper.get('[role="dialog"]').text()).toContain('Unsaved changes')
    await wrapper
      .findAll('[role="dialog"] button')
      .find((button) => button.text() === 'Cancel')!
      .trigger('click')
    await flushPromises()
    expect(
      fetchMock.mock.calls.some(
        (call) => (call[1] as RequestInit).method === 'POST',
      ),
    ).toBe(false)

    expect(wrapper.get('[data-testid="mark-audited"]').text()).toBe(
      'Mark audited',
    )
    expect(wrapper.find('[data-testid="mark-resolved"]').exists()).toBe(true)

    // Mark resolved without saving saves the decision first, then audits.
    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await wrapper.get('[data-testid="alternate"]').trigger('click')
    await flushPromises()

    const posts = fetchMock.mock.calls.filter(
      (call) => (call[1] as RequestInit).method === 'POST',
    )
    expect(posts.map((call) => String(call[0]))).toEqual([
      '/api/v1/seasons/2026/duplications/g1/members/r2',
      '/api/v1/seasons/2026/duplications/g1/audit',
    ])
    expect(bodyOf(posts[0] as unknown[])).toEqual({
      decision: 'not_duplicate',
      confirm: true,
      expected_version: 3,
    })
    expect(bodyOf(posts[1] as unknown[])).toEqual({ expected_version: 3 })
    expect(bodyOf(posts[1] as unknown[])).not.toHaveProperty('values')
    expect(wrapper.get('[data-testid="decision-notice"]').text()).toBe(
      'Duplication resolved.',
    )
    expect(wrapper.get('thead').text()).not.toContain('Current (editable)')
    expect(wrapper.find('[data-testid="mark-audited"]').exists()).toBe(false)
  })

  it('reloads the group when the route parameter changes', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(200, { ...detail(), group_key: 'key-1' })
          : url.includes('/duplications/g2')
            ? jsonResponse(200, {
                ...detail(),
                id: 'g2',
                group_key: 'key-2',
                entity: 'family',
              })
            : undefined,
    ])
    const { wrapper, router } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()
    expect(wrapper.get('h1').text()).toContain('key-1')

    await router.push('/registry/duplications/g2')
    await flushPromises()

    expect(
      fetchMock.mock.calls.some((call) =>
        String(call[0]).includes('/duplications/g2'),
      ),
    ).toBe(true)
    expect(wrapper.get('h1').text()).toContain('key-2')
  })

  it('saves the edited current values onto the screened row', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'PATCH' && url.includes('/children/r1'))
          return jsonResponse(200, {
            entity: 'child',
            key: 'r1',
            row: {
              zite_record_id: 'r1',
              first_name: 'Annie',
              status: 'new',
            },
            baseline: {},
            submissions: [],
            status: 'new',
            row_version: 4,
            last_updated_by: 'cmendres',
            last_updated_at: '2026-11-20T10:00:00Z',
            audited_at: null,
            diagnostics: {},
          })
        if (url.includes('/duplications/g1')) return jsonResponse(200, detail())
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const input = wrapper.get('input[name="first_name"]')
    await input.setValue('Annie')
    expect(wrapper.get('[data-testid="save"]').attributes('disabled')).toBeUndefined()

    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()

    const patch = fetchMock.mock.calls.find(
      (call) => (call[1] as RequestInit).method === 'PATCH',
    )
    expect(String(patch![0])).toBe('/api/v1/seasons/2026/children/r1')
    expect(bodyOf(patch as unknown[])).toEqual({
      first_name: 'Annie',
      dob: null,
    })
    const headers = (patch![1] as RequestInit).headers as Record<string, string>
    expect(headers['If-Match']).toBe('3')
    expect(wrapper.get('[data-testid="decision-notice"]').text()).toContain(
      'Saved',
    )
  })

  it('shows the current binding line and makes the column read-only on an audited row', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail([
                member({
                  zite_record_id: 'r1',
                  survivor: true,
                  row_status: 'audited',
                  screened: {
                    zite_record_id: 'r1',
                    first_name: 'Ann',
                    status: 'audited',
                    row_version: 3,
                  },
                }),
              ]),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="current-binding"]').text()).toBe(
      'Current column: the surviving entry, r1.',
    )
    expect(wrapper.get('[data-testid="current-readonly"]').text()).toBe(
      'This row is audited — its values are final.',
    )
    expect(
      (wrapper.get('input[name="first_name"]').element as HTMLInputElement)
        .readOnly,
    ).toBe(true)
  })

  it('keeps the legacy audited view for a multi-member audited group', async () => {
    const rows = [
      member({
        zite_record_id: 'r1',
        survivor: true,
        row_status: 'audited',
        screened: {
          zite_record_id: 'r1',
          first_name: 'Ann',
          status: 'audited',
          row_version: 3,
        },
      }),
      member({
        zite_record_id: 'r2',
        survivor: false,
        decision: 'not_duplicate',
        assigned_id: '1B',
        state: 'released',
        row_key: 'r2',
        raw: { first_name: 'Anne' },
        screened: null,
      }),
    ]
    const audited = {
      status: 'audited',
      audited_at: '2026-11-20T10:00:00Z',
    }
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/audit'))
          return jsonResponse(200, detail(rows, audited))
        if (url.includes('/duplications/g1'))
          return jsonResponse(200, detail(rows, audited))
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: () => {
        seedSeason()
        const session = useSessionStore()
        session.me = {
          username: 'cmendres',
          roles: ['admin', 'coordinator', 'auditor'],
          csrf_token: 't',
        }
      },
    })
    await flushPromises()

    expect(wrapper.get('thead').text()).toContain('Current (editable)')
    expect(
      (wrapper.get('input[name="first_name"]').element as HTMLInputElement)
        .readOnly,
    ).toBe(true)
    const button = wrapper.get('[data-testid="mark-audited"]')
    expect(button.text()).toBe('Re-audit')
    expect(button.attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="mark-resolved"]').exists()).toBe(false)
    const undo = wrapper.get('[data-testid="undo-audit"]')
    expect(undo.text()).toBe('Undo audit')
    expect(undo.attributes('title')).toBe(
      'Undo the audit: the entry returns to new so its values can change.',
    )

    await button.trigger('click')
    await flushPromises()

    const post = fetchMock.mock.calls.find(
      (call) =>
        (call[1] as RequestInit).method === 'POST' &&
        String(call[0]).endsWith('/audit'),
    )
    expect(post).toBeDefined()
    expect(wrapper.get('[data-testid="decision-notice"]').text()).toBe(
      'Duplication marked audited.',
    )
  })

  it('offers Undo audit to an admin and posts /unaudit', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/unaudit'))
          return jsonResponse(
            200,
            detail([member({ zite_record_id: 'r1', survivor: true })], {
              status: 'resolved',
            }),
          )
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            detail([member({ zite_record_id: 'r1', survivor: true })], {
              status: 'audited',
              audited_at: '2026-11-20T10:00:00Z',
            }),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: () => {
        seedSeason()
        const session = useSessionStore()
        session.me = {
          username: 'cmendres',
          roles: ['admin', 'coordinator', 'auditor'],
          csrf_token: 't',
        }
      },
    })
    await flushPromises()

    const undo = wrapper.get('[data-testid="undo-audit"]')
    await undo.trigger('click')
    await flushPromises()

    const post = fetchMock.mock.calls.find(
      (call) =>
        (call[1] as RequestInit).method === 'POST' &&
        String(call[0]).endsWith('/unaudit'),
    )
    expect(post).toBeDefined()
    expect(wrapper.get('[data-testid="decision-notice"]').text()).toContain(
      'undone',
    )
  })

  it('hides Undo audit from non-admins', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail([member({ zite_record_id: 'r1', survivor: true })], {
                status: 'audited',
                audited_at: '2026-11-20T10:00:00Z',
              }),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="undo-audit"]').exists()).toBe(false)
  })

  it('lists children for a family group and saves family assignments', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/children'))
          return jsonResponse(
            200,
            detail(
              [
                member({
                  zite_record_id: 'f1',
                  survivor: true,
                  row_key: '10',
                }),
                member({
                  zite_record_id: 'f2',
                  survivor: false,
                  decision: 'not_duplicate',
                  assigned_id: '20',
                  state: 'released',
                  row_key: '20',
                }),
              ],
              {
                entity: 'family',
                status: 'resolved',
                children: [
                  {
                    zite_record_id: 'c1',
                    first_name: 'Ann',
                    dob: '2018-01-01',
                    family_id: 20,
                    angel_id: '20A',
                  },
                ],
              },
            ),
          )
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            detail(
              [
                member({
                  zite_record_id: 'f1',
                  survivor: true,
                  row_key: '10',
                }),
                member({
                  zite_record_id: 'f2',
                  survivor: false,
                  decision: 'not_duplicate',
                  assigned_id: '20',
                  state: 'released',
                  row_key: '20',
                }),
              ],
              {
                entity: 'family',
                status: 'resolved',
                children: [
                  {
                    zite_record_id: 'c1',
                    first_name: 'Ann',
                    dob: '2018-01-01',
                    family_id: 10,
                    angel_id: '10A',
                  },
                ],
              },
            ),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const childrenSection = wrapper.get('[data-testid="group-children"]')
    expect(childrenSection.text()).toContain('Ann')
    expect(childrenSection.text()).toContain('2018-01-01')
    expect(childrenSection.text()).toContain('10')

    const select = wrapper.get('[data-testid="child-family-select"]')
    expect((select.element as HTMLSelectElement).value).toBe('10')

    await select.setValue('20')
    await flushPromises()

    const saveButton = wrapper.get('[data-testid="save-children"]')
    expect(saveButton.attributes('disabled')).toBeUndefined()
    await saveButton.trigger('click')
    await flushPromises()

    const post = fetchMock.mock.calls.find(
      (call) =>
        (call[1] as RequestInit).method === 'POST' &&
        String(call[0]).endsWith('/children'),
    )
    expect(post).toBeDefined()
    expect(String(post![0])).toBe(
      '/api/v1/seasons/2026/duplications/g1/children',
    )
    expect(bodyOf(post as unknown[])).toEqual({ assignments: { c1: 20 } })
    expect(wrapper.get('[data-testid="decision-notice"]').text()).toContain(
      'Family assignments saved',
    )
  })

  it('lists the children attributed to each family entry in the member column', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail(
                [
                  member({
                    zite_record_id: 'f1',
                    survivor: true,
                    row_key: '10',
                    children: [
                      {
                        zite_record_id: 'c1',
                        first_name: 'Ann',
                        dob: '2018-01-01',
                        family_id: 10,
                        angel_id: '10A',
                      },
                    ],
                  }),
                  member({
                    zite_record_id: 'f2',
                    survivor: false,
                    decision: 'not_duplicate',
                    assigned_id: '20',
                    state: 'released',
                    row_key: '20',
                    children: [
                      {
                        zite_record_id: 'c2',
                        first_name: 'Anne',
                        dob: '2019-02-02',
                        family_id: 20,
                        angel_id: '20A',
                      },
                    ],
                  }),
                ],
                { entity: 'family', status: 'resolved' },
              ),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const f1Children = wrapper.get('th[data-member="f1"] [data-testid="member-children"]')
    expect(f1Children.text()).toContain('Children submitted with this entry')
    expect(f1Children.text()).toContain('Ann')
    expect(f1Children.text()).toContain('2018-01-01')

    const f2Children = wrapper.get('th[data-member="f2"] [data-testid="member-children"]')
    expect(f2Children.text()).toContain('Anne')
    expect(f2Children.text()).toContain('2019-02-02')
  })

  it('shows no per-member children block for a child group', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail([
                member(),
                member({ zite_record_id: 'r2', survivor: false }),
              ]),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="member-children"]').exists()).toBe(false)
  })

  it('names the entry each child was submitted with in the assignment table', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail(
                [
                  member({
                    zite_record_id: 'f1',
                    survivor: true,
                    row_key: '10',
                    children: [
                      {
                        zite_record_id: 'c1',
                        first_name: 'Ann',
                        dob: '2018-01-01',
                        family_id: 10,
                        angel_id: '10A',
                      },
                    ],
                  }),
                  member({
                    zite_record_id: 'f2',
                    survivor: false,
                    decision: 'not_duplicate',
                    assigned_id: '20',
                    state: 'released',
                    row_key: '20',
                    children: [
                      {
                        zite_record_id: 'c2',
                        first_name: 'Anne',
                        dob: '2019-02-02',
                        family_id: 20,
                        angel_id: '20A',
                      },
                    ],
                  }),
                ],
                {
                  entity: 'family',
                  status: 'resolved',
                  children: [
                    {
                      zite_record_id: 'c1',
                      first_name: 'Ann',
                      dob: '2018-01-01',
                      family_id: 10,
                      angel_id: '10A',
                    },
                    {
                      zite_record_id: 'c2',
                      first_name: 'Anne',
                      dob: '2019-02-02',
                      family_id: 20,
                      angel_id: '20A',
                    },
                  ],
                },
              ),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    expect(wrapper.get('tr[data-child="c1"]').text()).toContain('f1')
    expect(wrapper.get('tr[data-child="c2"]').text()).toContain('f2')
  })

  it('shows each child’s audit status and sponsor match in the children table', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail(
                [member({ zite_record_id: 'f1', row_key: '10' })],
                {
                  entity: 'family',
                  status: 'resolved',
                  children: [
                    {
                      zite_record_id: 'c1',
                      first_name: 'Ann',
                      dob: '2018-01-01',
                      family_id: 10,
                      angel_id: '10A',
                      status: 'audited',
                      assigned_sponsor_id: 7,
                    },
                    {
                      zite_record_id: 'c2',
                      first_name: 'Anne',
                      dob: '2019-02-02',
                      family_id: 10,
                      angel_id: '10B',
                      status: 'new',
                      assigned_sponsor_id: null,
                    },
                  ],
                },
              ),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const matched = wrapper.get('tr[data-child="c1"]')
    expect(matched.get('[data-testid="child-status"]').text()).toBe('audited')
    expect(matched.get('[data-testid="child-sponsor"]').text()).toBe(
      'sponsor 7',
    )

    const unmatched = wrapper.get('tr[data-child="c2"]')
    expect(unmatched.get('[data-testid="child-status"]').text()).toBe('new')
    expect(unmatched.get('[data-testid="child-sponsor"]').text()).toBe('—')
  })
})

/** A stateful mock server for a two-member group: decisions round-trip
 * through `stored`, so every save renders back what the server kept. */
function statefulGroup(entity: 'child' | 'family' | 'sponsor') {
  const stored: Record<string, string | null> = { m1: null, m2: null }
  const familyChild = {
    zite_record_id: 'c1',
    first_name: 'Ann',
    dob: '2018-01-01',
    family_id: 10,
    angel_id: '10A',
    status: 'new',
    assigned_sponsor_id: null,
  }
  const memberOf = (id: string) =>
    member({
      zite_record_id: id,
      survivor: id === 'm1',
      row_key: entity === 'sponsor' ? (id === 'm1' ? '10' : '11') : id,
      raw: { first_name: id === 'm1' ? 'Ann' : 'Anne' },
      screened:
        entity === 'sponsor'
          ? {
              zite_record_id: id,
              sponsor_id: id === 'm1' ? 10 : 11,
              first_name: id === 'm1' ? 'Ann' : 'Anne',
              status: 'new',
            }
          : {
              zite_record_id: id,
              first_name: id === 'm1' ? 'Ann' : 'Anne',
              status: 'new',
              // A child needs a family attached before it can be released.
              family_id: 5,
            },
      decision: stored[id] as string | null,
      ...(entity === 'family' ? { children: [familyChild] } : {}),
    })
  const currentDetail = () =>
    detail([memberOf('m1'), memberOf('m2')], {
      entity,
      ...(entity === 'family' ? { children: [familyChild] } : {}),
      ...(entity === 'sponsor'
        ? { current_row_key: '10', current: { first_name: 'Ann' } }
        : {}),
    })
  return {
    stored,
    fetchMock: mockRoutes([
      (url, init) => {
        const hit = /\/members\/(m1|m2)$/.exec(String(url))
        if (init.method === 'POST' && hit) {
          const body = bodyOf([url, init])
          stored[hit[1]!] = body.decision === 'clear' ? null : (body.decision as string)
          return jsonResponse(200, currentDetail())
        }
        // The audit / un-audit / children endpoints just return the group.
        if (url.includes('/duplications/g1'))
          return jsonResponse(200, currentDetail())
        return undefined
      },
    ]),
  }
}

/** The second member's checkbox of one kind, with its rendered state. */
type MountedWrapper = Awaited<ReturnType<typeof mountRouted>>['wrapper']
function memberBox(wrapper: MountedWrapper, testid: 'not-duplicate' | 'ignore') {
  return wrapper.get(`th[data-member="m2"] [data-testid="${testid}"]`)
}

/** Confirm whatever dialog is open (the release/ignore prompt), if any. */
async function confirmIfOpen(wrapper: MountedWrapper): Promise<void> {
  const confirm = wrapper.find('[data-testid="confirm"]')
  if (confirm.exists()) {
    await confirm.trigger('click')
    await flushPromises()
  }
}

describe('duplication decision round trips', () => {
  it.each(['child', 'family', 'sponsor'] as const)(
    'round-trips not_duplicate on a %s group through the server',
    async (entity) => {
      const group = statefulGroup(entity)
      const { wrapper } = await mountRouted(DuplicationDetailView, {
        path: '/registry/duplications/g1',
        setup: seedSeason,
      })
      await flushPromises()

      const box = () => memberBox(wrapper, 'not-duplicate')
      // Fresh release: the dialog asks first, then the decision is held pending.
      await box().setValue(true)
      await confirmIfOpen(wrapper)
      expect((box().element as HTMLInputElement).checked).toBe(true)
      expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(true)

      await wrapper.get('[data-testid="save"]').trigger('click')
      await flushPromises()
      expect((box().element as HTMLInputElement).checked).toBe(true)
      expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(false)
      expect(group.stored.m2).toBe('not_duplicate')

      // Un-checking a stored decision is a direct click (no dialog) queuing clear.
      await box().setValue(false)
      await confirmIfOpen(wrapper)
      expect((box().element as HTMLInputElement).checked).toBe(false)

      await wrapper.get('[data-testid="save"]').trigger('click')
      await flushPromises()
      expect((box().element as HTMLInputElement).checked).toBe(false)
      expect(group.stored.m2).toBe(null)

      // Re-release round-trips again: dialog, save, stored.
      await box().setValue(true)
      await confirmIfOpen(wrapper)
      expect((box().element as HTMLInputElement).checked).toBe(true)

      await wrapper.get('[data-testid="save"]').trigger('click')
      await flushPromises()
      expect(group.stored.m2).toBe('not_duplicate')
    },
  )

  it.each(['child', 'family', 'sponsor'] as const)(
    'round-trips ignore on a %s group through the server',
    async (entity) => {
      const group = statefulGroup(entity)
      const { wrapper } = await mountRouted(DuplicationDetailView, {
        path: '/registry/duplications/g1',
        setup: seedSeason,
      })
      await flushPromises()

      const box = () => memberBox(wrapper, 'ignore')
      await box().setValue(true)
      await confirmIfOpen(wrapper)
      expect((box().element as HTMLInputElement).checked).toBe(true)

      await wrapper.get('[data-testid="save"]').trigger('click')
      await flushPromises()
      expect((box().element as HTMLInputElement).checked).toBe(true)
      expect(wrapper.find('[data-testid="pending-decision"]').exists()).toBe(false)
      expect(group.stored.m2).toBe('ignore')

      // Un-ignoring a stored ignore is a direct click (no dialog) queuing clear.
      await box().setValue(false)
      await confirmIfOpen(wrapper)
      expect((box().element as HTMLInputElement).checked).toBe(false)

      await wrapper.get('[data-testid="save"]').trigger('click')
      await flushPromises()
      expect((box().element as HTMLInputElement).checked).toBe(false)
      expect(group.stored.m2).toBe(null)
    },
  )

  it('disables not_duplicate on a child whose row has no family, with the hint', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail([
                member({
                  screened: {
                    zite_record_id: 'r1',
                    first_name: 'Ann',
                    status: 'new',
                    row_version: 3,
                    // No family attached yet.
                    family_id: null,
                  },
                }),
              ]),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const blocked = wrapper.get('[data-testid="not-duplicate"]')
    expect(blocked.attributes('disabled')).toBeDefined()
    expect(blocked.attributes('title')).toBe(
      'no family yet — audit this child first to attach it to a family',
    )
  })
})

describe('duplication kind', () => {
  it('renders the kind chips and sends the chosen kind in the request and URL', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/duplications?')
          ? jsonResponse(200, { items: [], total: 0, page: 1, page_size: 50 })
          : undefined,
    ])
    const { wrapper, router } = await mountRouted(DuplicationListView, {
      path: '/registry/duplications',
      setup: seedSeason,
    })
    await flushPromises()

    const chips = () => wrapper.findAll('[data-testid="kind-chip"]')
    expect(chips().map((chip) => chip.text())).toEqual([
      'All',
      'Duplicate submissions',
      'Assigned Angel ID conflicts',
    ])
    expect(chips()[0]!.attributes('aria-pressed')).toBe('true')

    await chips()[2]!.trigger('click')
    await flushPromises()

    expect(String(fetchMock.mock.calls.at(-1)?.[0])).toContain(
      'kind=angel_claim_conflict',
    )
    expect(router.currentRoute.value.query.kind).toBe('angel_claim_conflict')
    expect(chips()[2]!.attributes('aria-pressed')).toBe('true')
    expect(chips()[0]!.attributes('aria-pressed')).toBe('false')
  })

  it('labels each group with its kind and restores the kind filter from the URL', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/duplications?')
          ? jsonResponse(200, {
              items: [
                GROUPS[0],
                {
                  ...GROUPS[1],
                  id: 'g3',
                  entity: 'sponsor',
                  kind: 'angel_claim_conflict',
                  group_key: '12A',
                },
              ],
              total: 2,
              page: 1,
              page_size: 50,
            })
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationListView, {
      path: '/registry/duplications?kind=angel_claim_conflict',
      setup: seedSeason,
    })
    await flushPromises()

    expect(String(fetchMock.mock.calls[0]?.[0])).toContain(
      'kind=angel_claim_conflict',
    )
    const badges = wrapper.findAll('[data-testid="kind-badge"]')
    expect(badges.map((badge) => badge.text())).toEqual([
      'Duplicate submission',
      'Assigned Angel ID conflict',
    ])
    expect(
      wrapper.findAll('[data-testid="kind-chip"]')[2]!.attributes('aria-pressed'),
    ).toBe('true')
    expect(wrapper.find('input[name="q"]').attributes('placeholder')).toContain(
      'angel ID',
    )
  })

  it('shows the contested angel id and both decisions for an angel claim conflict', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail(
                [
                  member({
                    zite_record_id: 'walmart',
                    survivor: false,
                    raw: { first_name: 'Walmart', prior_assigned_angel_ids: '12A' },
                    screened: { zite_record_id: 'walmart', row_version: 1 },
                  }),
                  member({
                    zite_record_id: 'r2',
                    survivor: true,
                    raw: { first_name: 'Ann', prior_assigned_angel_ids: '12A' },
                    screened: null,
                  }),
                ],
                { entity: 'sponsor', kind: 'angel_claim_conflict', group_key: '12A' },
              ),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1?kind=angel_claim_conflict',
      setup: seedSeason,
    })
    await flushPromises()

    expect(String(fetchMock.mock.calls[0]?.[0])).toContain(
      'kind=angel_claim_conflict',
    )
    expect(wrapper.get('h1').text()).toBe('Angel ID 12A')
    expect(wrapper.get('[data-testid="contested-angel-id"]').text()).toContain('12A')
    const explainer = wrapper.get('[data-testid="contest-explainer"]').text()
    expect(explainer).toContain('Ignore')
    expect(explainer).toContain('settles the contest')
    expect(explainer).toContain('Not duplicate')
    expect(explainer).toContain('settles nothing')
    const claims = wrapper.findAll('[data-testid="member-angel-claim"]')
    expect(claims.map((claim) => claim.text())).toEqual([
      'Assigned Angel ID: 12A',
      'Assigned Angel ID: 12A',
    ])
  })
})

/** A saved entity response, as the entity PATCH returns it. */
function entityResponse(entity: string, row: Record<string, unknown>) {
  return jsonResponse(200, {
    entity,
    key: String(row.zite_record_id),
    row,
    baseline: {},
    submissions: [],
    status: 'new',
    row_version: 4,
    last_updated_by: 'cmendres',
    last_updated_at: '2026-11-20T10:00:00Z',
    audited_at: null,
    diagnostics: {},
  })
}

describe('duplication merged current column', () => {
  it('shows the merged values: the newest value wins and an older value fills a blank', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail(
                [
                  member({
                    zite_record_id: 'r1',
                    survivor: true,
                    raw: { first_name: 'Ann', dob: '' },
                    screened: { zite_record_id: 'r1', first_name: 'Old', dob: null, status: 'new' },
                  }),
                  member({
                    zite_record_id: 'r2',
                    survivor: false,
                    raw: { first_name: 'Ann', dob: '2019-02-02' },
                    screened: null,
                    row_version: null,
                  }),
                ],
                { current: { first_name: 'Ann', dob: '2019-02-02' }, current_row_key: 'r1' },
              ),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    // The merged first name overrides the stored one; the stored dob is blank, so the older value fills it.
    expect(
      (wrapper.get('input[name="first_name"]').element as HTMLInputElement).value,
    ).toBe('Ann')
    expect(
      (wrapper.get('input[name="dob"]').element as HTMLInputElement).value,
    ).toBe('2019-02-02')
    expect(wrapper.get('[data-testid="current-explainer"]').text()).toContain(
      'newest submission',
    )
  })

  it('locks the current column to the audited, dispatched entry and shows each entry status', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail(
                [
                  member({
                    zite_record_id: 'r1',
                    survivor: true,
                    raw: { first_name: 'Ann' },
                    screened: {
                      zite_record_id: 'r1',
                      first_name: 'Ann',
                      status: 'audited',
                      assigned_sponsor_id: 7,
                    },
                    row_status: 'audited',
                  }),
                  member({
                    zite_record_id: 'r2',
                    survivor: false,
                    raw: { first_name: 'Maxine' },
                    screened: null,
                    row_version: null,
                    row_key: '',
                    row_status: null,
                  }),
                ],
                {
                  current: { first_name: 'Ann' },
                  current_row_key: 'r1',
                  current_locked: true,
                },
              ),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    // The locked explainer names the finality, not the fold.
    expect(wrapper.get('[data-testid="current-explainer"]').text()).toContain(
      'values are final',
    )
    // The audited entry's stored value wins over the new submission's.
    expect(
      (wrapper.get('input[name="first_name"]').element as HTMLInputElement)
        .value,
    ).toBe('Ann')
    expect(
      wrapper.get('input[name="first_name"]').attributes('readonly'),
    ).toBeDefined()
    // Each entry's own row status is visible in its column.
    const statuses = wrapper
      .findAll('[data-testid="member-row-status"]')
      .map((cell) => cell.text())
    expect(statuses[0]).toContain('audited')
    const sponsored = wrapper.findAll('[data-testid="member-sponsored"]')
    expect(sponsored).toHaveLength(1)
    expect(sponsored[0]!.text()).toContain('7')
  })

  it('orders the field rows like the individual audit pages', async () => {
    // Raw keys arrive in a deliberately different order than the
    // editor's field order.
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail([
                member({
                  raw: {
                    dob: '2018-01-01',
                    primary_email: 'ann@example.org',
                    first_name: 'Ann',
                    gender: 'F',
                  },
                  screened: {
                    zite_record_id: 'r1',
                    first_name: 'Ann',
                    status: 'new',
                  },
                }),
              ]),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const order = wrapper
      .findAll('tr[data-field]')
      .map((row) => row.attributes('data-field') ?? '')
    const editorOrder = ENTITY_FIELDS.child.map((spec) => spec.field)
    const expected = [
      ...editorOrder.filter((field) => order.includes(field)),
      ...order.filter((field) => !editorOrder.includes(field)),
    ]
    expect(order).toEqual(expected)
    // Concretely: the editor's first fields lead the table.
    expect(order.slice(0, 3)).toEqual(['first_name', 'primary_email', 'dob'])
  })

  const sponsorMembers = (decisionOfS2: Record<string, unknown> = {}) => [
    member({
      zite_record_id: 's1',
      row_key: '10',
      survivor: true,
      raw: { first_name: 'Ann' },
      screened: { zite_record_id: 's1', sponsor_id: 10, first_name: 'Ann', status: 'new' },
      row_version: 3,
    }),
    member({
      zite_record_id: 's2',
      row_key: '11',
      survivor: false,
      raw: { first_name: 'Anne' },
      screened: { zite_record_id: 's2', sponsor_id: 11, first_name: 'Anne', status: 'new' },
      row_version: 4,
      ...decisionOfS2,
    }),
  ]
  const sponsorDetail = (
    members: unknown[],
    overrides: Record<string, unknown> = {},
  ) =>
    detail(members, {
      entity: 'sponsor',
      current_row_key: '10',
      current: { first_name: 'Ann' },
      ...overrides,
    })

  it('counts a queued clear as undecided when auditing (both released)', async () => {
    // Both members stand released; un-checking one queues a clear. The
    // queued un-check must count as undecided again, so the audit is not
    // blocked with "no submission is left to survive".
    const posts: Array<{ url: string; body: Record<string, unknown> }> = []
    let stored: Record<string, string | null> = {
      s1: 'not_duplicate',
      s2: 'not_duplicate',
    }
    mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.includes('/members/')) {
          const id = String(url).split('/members/')[1]!
          const body = bodyOf([url, init] as unknown[])
          posts.push({ url: String(url), body })
          stored = { ...stored, [id]: (body.decision as string) === 'clear' ? null : (body.decision as string) }
          const rows = sponsorMembers().map((m) => ({
            ...m,
            decision: stored[m.zite_record_id] ?? null,
          }))
          return jsonResponse(200, sponsorDetail(rows))
        }
        if (init.method === 'POST' && url.endsWith('/audit')) {
          posts.push({
            url: String(url),
            body: bodyOf([url, init] as unknown[]),
          })
          const rows = sponsorMembers().map((m) => ({
            ...m,
            decision: stored[m.zite_record_id] ?? null,
            row_status: m.zite_record_id === 's1' ? 'new' : 'audited',
          }))
          return jsonResponse(
            200,
            sponsorDetail(rows, {
              status: 'resolved',
              audited_at: '2026-11-20T10:00:00Z',
            }),
          )
        }
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            sponsorDetail(
              sponsorMembers().map((m) => ({
                ...m,
                decision: stored[m.zite_record_id] ?? null,
              })),
            ),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    // Un-check the second member (sponsor 11's submission).
    const header = wrapper.find('th[data-member="s2"]')
    await header!.find('[data-testid="not-duplicate"]').setValue(false)
    await flushPromises()

    // Mark resolved: the queued clear makes s2 the survivor, so the
    // blocker must not open; the unsaved-changes dialog does.
    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('No submission is left to survive')
    expect(wrapper.find('[data-testid="confirm"]').exists()).toBe(true)

    await wrapper.get('[data-testid="alternate"]').trigger('click')
    await flushPromises()

    expect(posts.map((post) => post.url.split('/seasons/2026/')[1])).toEqual([
      'duplications/g1/members/s2',
      'duplications/g1/audit',
    ])
    expect(posts[0]!.body).toEqual({
      decision: 'clear',
      confirm: true,
      expected_version: 4,
    })
    expect(posts[1]!.body).toEqual({ expected_version: 4 })
    expect(wrapper.find('[data-testid="decision-notice"]').text()).toBe(
      'Duplication resolved.',
    )
    expect(wrapper.get('thead').text()).not.toContain('Current (editable)')
    expect(wrapper.find('[data-testid="mark-audited"]').exists()).toBe(false)
  })

  it('un-checks a stored sponsor release via change alone and posts clear', async () => {
    // Regression: the change handler drives the state and snaps the box, so
    // un-checking can never leave a checked box over a cleared decision.
    const posts: Array<{ url: string; body: Record<string, unknown> }> = []
    mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/members/s2')) {
          posts.push({
            url: String(url),
            body: bodyOf([url, init] as unknown[]),
          })
          return jsonResponse(200, sponsorDetail(sponsorMembers()))
        }
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            sponsorDetail(
              sponsorMembers({ decision: 'not_duplicate', assigned_id: '11' }),
            ),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const header = wrapper.get('th[data-member="s2"]')
    const box = () => header.get('[data-testid="not-duplicate"]')
    expect((box().element as HTMLInputElement).checked).toBe(true)

    await box().setValue(false)
    await flushPromises()

    expect((box().element as HTMLInputElement).checked).toBe(false)
    expect(header.find('[data-testid="pending-decision"]').exists()).toBe(true)

    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()

    expect(posts.map((post) => post.url.split('/seasons/2026/')[1])).toEqual([
      'duplications/g1/members/s2',
    ])
    expect(posts[0]!.body).toEqual({
      decision: 'clear',
      confirm: true,
      expected_version: 4,
    })
  })

  it('renders a sponsor number row with a select over the group numbers', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(200, sponsorDetail(sponsorMembers()))
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const row = wrapper.get('[data-field="sponsor_id"]')
    expect(row.get('td').text()).toBe('Sponsor number')
    expect(row.findAll('td[data-member]').map((cell) => cell.text())).toEqual([
      '10',
      '11',
    ])
    const select = wrapper.get('[data-testid="sponsor-pick"]')
    expect(select.attributes('aria-label')).toBe('Sponsor number')
    expect(
      select.findAll('option').map((option) => option.element.value),
    ).toEqual(['10', '11'])
    expect((select.element as HTMLSelectElement).value).toBe('10')
  })

  it('rebinds the column to the picked member row', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(200, sponsorDetail(sponsorMembers()))
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()
    // Both members are undecided, so the screen's flagged survivor is provisional.
    expect(wrapper.get('[data-testid="current-binding"]').text()).toBe(
      'Current column: provisional — the submission the screening run kept, s1.',
    )

    await wrapper.get('[data-testid="sponsor-pick"]').setValue('11')
    await flushPromises()

    expect(wrapper.get('[data-testid="current-binding"]').text()).toBe(
      'Current column: the merged entry is written to s2, not the surviving entry.',
    )
    expect(
      (wrapper.get('[data-testid="sponsor-pick"]').element as HTMLSelectElement).value,
    ).toBe('11')
  })

  it('sends the sponsor number with the audit, but not with the entity patch', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'PATCH' && url.endsWith('/sponsors/10'))
          return entityResponse('sponsor', { zite_record_id: 's1', sponsor_id: 10, first_name: 'Annie', status: 'new' })
        if (init.method === 'POST' && url.endsWith('/audit'))
          return jsonResponse(200, sponsorDetail([sponsorMembers()[0]!], { status: 'audited' }))
        if (url.includes('/duplications/g1'))
          return jsonResponse(200, sponsorDetail([sponsorMembers()[0]!]))
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    // A single-member group keeps its editable column.
    await wrapper.get('input[name="first_name"]').setValue('Annie')
    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()

    const patch = fetchMock.mock.calls.find(
      (call) => (call[1] as RequestInit).method === 'PATCH',
    )
    expect(String(patch![0])).toBe('/api/v1/seasons/2026/sponsors/10')
    expect(bodyOf(patch as unknown[])).toEqual({ first_name: 'Annie' })
    expect(bodyOf(patch as unknown[])).not.toHaveProperty('sponsor_id')

    // Dirty the column again so the merge audit carries values and the pick.
    await wrapper.get('input[name="first_name"]').setValue('Annie2')
    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()
    const audit = fetchMock.mock.calls.find(
      (call) =>
        (call[1] as RequestInit).method === 'POST' &&
        String(call[0]).endsWith('/audit'),
    )
    expect(bodyOf(audit as unknown[]).values).toHaveProperty('sponsor_id', 10)
    expect(bodyOf(audit as unknown[]).expected_version).toBe(4)
  })

  it('disables an ignored member’s number and says why', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              sponsorDetail([
                ...sponsorMembers({
                  decision: 'ignore',
                  state: 'discarded',
                }),
                member({
                  zite_record_id: 's3',
                  row_key: '12',
                  survivor: false,
                  raw: { first_name: 'Anna' },
                  screened: {
                    zite_record_id: 's3',
                    sponsor_id: 12,
                    first_name: 'Anna',
                    status: 'new',
                  },
                  row_version: 5,
                }),
              ]),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const options = wrapper.findAll('[data-testid="sponsor-pick"] option')
    expect(options[0]!.attributes('disabled')).toBeUndefined()
    expect(options[1]!.attributes('disabled')).toBeDefined()
    expect(options[1]!.attributes('title')).toBe(
      'ignored — un-ignore that row on its own row first',
    )
    expect(wrapper.get('[data-testid="sponsor-ignored-hint"]').text()).toContain(
      'un-ignore that row on its own row first',
    )
  })

  it('marks a field the auditor changed as differs, and leaves untouched fields unmarked', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail(
                [
                  member({
                    zite_record_id: 'r1',
                    survivor: true,
                    raw: { first_name: 'Ann', dob: '2018-01-01' },
                    screened: { zite_record_id: 'r1', first_name: 'Ann', dob: '2018-01-01', status: 'new' },
                  }),
                  member({
                    zite_record_id: 'r2',
                    survivor: false,
                    raw: { first_name: 'Ann', dob: '' },
                    screened: null,
                    row_version: null,
                  }),
                ],
                { current: { first_name: 'Ann', dob: '2018-01-01' }, current_row_key: 'r1' },
              ),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    expect(wrapper.find('[data-field="first_name"] [data-testid="diff-marker"]').exists()).toBe(false)
    await wrapper.get('input[name="first_name"]').setValue('Annie')
    expect(wrapper.find('[data-field="first_name"] [data-testid="diff-marker"]').exists()).toBe(true)
    expect(wrapper.find('[data-field="dob"] [data-testid="diff-marker"]').exists()).toBe(false)
  })

  it('enables Save current values when the merged values differ from the stored row, with no edit', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'PATCH' && url.includes('/children/r1'))
          return entityResponse('child', { zite_record_id: 'r1', first_name: 'Anne', dob: '2018-01-01', status: 'new' })
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            detail(
              [
                member({
                  zite_record_id: 'r1',
                  survivor: true,
                  raw: { first_name: 'Anne', dob: '2018-01-01' },
                  screened: { zite_record_id: 'r1', first_name: 'Ann', dob: '2018-01-01', status: 'new' },
                }),
              ],
              { current: { first_name: 'Anne' }, current_row_key: 'r1' },
            ),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    const save = wrapper.get('[data-testid="save"]')
    expect(save.attributes('disabled')).toBeUndefined()
    await save.trigger('click')
    await flushPromises()

    const patch = fetchMock.mock.calls.find(
      (call) => (call[1] as RequestInit).method === 'PATCH',
    )
    expect(bodyOf(patch as unknown[])).toEqual({ first_name: 'Anne', dob: '2018-01-01' })
  })
})

describe('duplication manual groups', () => {
  const manualMember = (id: 'm1' | 'm2', decision: string | null = null) =>
    member({
      zite_record_id: id,
      row_key: id === 'm1' ? '34' : '99',
      survivor: false,
      raw:
        id === 'm1'
          ? { first_name: 'Ann', dob: '2018-01-01' }
          : { first_name: 'Anne', dob: '' },
      screened: {
        zite_record_id: id,
        sponsor_id: id === 'm1' ? 34 : 99,
        first_name: id === 'm1' ? 'Ann' : 'Anne',
        dob: id === 'm1' ? '2018-01-01' : null,
        status: 'new',
        row_version: id === 'm1' ? 3 : 4,
      },
      row_version: id === 'm1' ? 3 : 4,
      decision,
    })
  const manualDetail = (
    members: unknown[] = [manualMember('m1'), manualMember('m2')],
    overrides: Record<string, unknown> = {},
  ) =>
    detail(members, {
      entity: 'sponsor',
      group_key: 'manual:34|99',
      current: {},
      current_row_key: '',
      ...overrides,
    })

  it('binds the column to the first member of a manual group and seeds the pick', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(200, manualDetail())
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    // No survivor flag on either member: the column still binds to a real row.
    expect(wrapper.get('thead').text()).toContain('Current (editable)')
    expect(
      (wrapper.get('input[name="first_name"]').element as HTMLInputElement).value,
    ).toBe('Ann')
    expect(
      (wrapper.get('[data-testid="sponsor-pick"]').element as HTMLSelectElement)
        .value,
    ).toBe('34')

    await wrapper.get('[data-testid="sponsor-pick"]').setValue('99')
    await flushPromises()

    // seedDraft fills the cells immediately; no reload.
    expect(
      (wrapper.get('input[name="first_name"]').element as HTMLInputElement).value,
    ).toBe('Anne')
    expect(
      (wrapper.get('[data-testid="sponsor-pick"]').element as HTMLSelectElement)
        .value,
    ).toBe('99')
    expect(
      fetchMock.mock.calls.every(
        (call) =>
          ((call[1] as RequestInit | undefined)?.method ?? 'GET') === 'GET',
      ),
    ).toBe(true)
  })

  it('saves values while pending and sends a resolve-only body once recorded', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'PATCH' && url.endsWith('/sponsors/34'))
          return jsonResponse(200, {
            entity: 'sponsor',
            key: '34',
            row: {
              zite_record_id: 'm1',
              sponsor_id: 34,
              first_name: 'Annie',
              dob: '2018-01-01',
              status: 'new',
            },
            baseline: {},
            submissions: [],
            status: 'new',
            row_version: 4,
            last_updated_by: 'cmendres',
            last_updated_at: '2026-11-20T10:00:00Z',
            audited_at: null,
            diagnostics: {},
          })
        if (init.method === 'POST' && url.endsWith('/audit'))
          return jsonResponse(
            200,
            manualDetail([manualMember('m1', 'ignore'), manualMember('m2')], {
              status: 'resolved',
              audited_at: '2026-11-20T10:00:00Z',
            }),
          )
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            manualDetail([manualMember('m1'), manualMember('m2', 'ignore')], {
              status: 'resolved',
            }),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    // One member decided, group not recorded: the column stays writable.
    expect(wrapper.get('thead').text()).toContain('Current (editable)')
    await wrapper.get('input[name="first_name"]').setValue('Annie')
    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()

    const patch = fetchMock.mock.calls.find(
      (call) => (call[1] as RequestInit).method === 'PATCH',
    )
    expect(bodyOf(patch as unknown[])).toMatchObject({ first_name: 'Annie' })

    await wrapper.get('[data-testid="mark-resolved"]').trigger('click')
    await flushPromises()

    const audit = fetchMock.mock.calls.find(
      (call) =>
        (call[1] as RequestInit).method === 'POST' &&
        String(call[0]).endsWith('/audit'),
    )
    expect(bodyOf(audit as unknown[])).toEqual({ expected_version: 4 })
    expect(wrapper.get('thead').text()).not.toContain('Current (editable)')
  })

  it('carries the picked row and values when the dialog confirm merges', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/audit'))
          return jsonResponse(
            200,
            manualDetail(
              [manualMember('m1'), manualMember('m2', 'not_duplicate')],
              { status: 'audited', audited_at: '2026-11-20T10:00:00Z' },
            ),
          )
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            manualDetail(
              [manualMember('m1'), manualMember('m2', 'not_duplicate')],
              { status: 'resolved' },
            ),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    // Pick the second row, then make the current column dirty.
    await wrapper.get('[data-testid="sponsor-pick"]').setValue('99')
    await wrapper.get('input[name="first_name"]').setValue('Annie')
    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await flushPromises()

    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('Save and mark audited')
    expect(dialog.text()).toContain('Mark resolved without saving')

    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    const audit = fetchMock.mock.calls.find(
      (call) =>
        (call[1] as RequestInit).method === 'POST' &&
        String(call[0]).endsWith('/audit'),
    )
    expect(bodyOf(audit as unknown[])).toMatchObject({
      values: { first_name: 'Annie', sponsor_id: 99 },
      expected_version: 4,
    })
    expect(wrapper.get('[data-testid="decision-notice"]').text()).toBe(
      'Duplication marked audited.',
    )
  })

  it('carries the picked row and values on a clean Mark audited', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (init.method === 'POST' && url.endsWith('/audit'))
          return jsonResponse(
            200,
            manualDetail(
              [manualMember('m1'), manualMember('m2', 'not_duplicate')],
              { status: 'audited', audited_at: '2026-11-20T10:00:00Z' },
            ),
          )
        if (url.includes('/duplications/g1'))
          return jsonResponse(
            200,
            manualDetail(
              [manualMember('m1'), manualMember('m2', 'not_duplicate')],
              { status: 'resolved' },
            ),
          )
        return undefined
      },
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    // Clean draft: Mark audited carries the column and the picked row.
    await wrapper.get('[data-testid="sponsor-pick"]').setValue('99')
    await flushPromises()
    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await flushPromises()

    const audit = fetchMock.mock.calls.find(
      (call) =>
        (call[1] as RequestInit).method === 'POST' &&
        String(call[0]).endsWith('/audit'),
    )
    expect(bodyOf(audit as unknown[])).toMatchObject({
      values: { sponsor_id: 99 },
      expected_version: 4,
    })
    expect(wrapper.get('[data-testid="decision-notice"]').text()).toBe(
      'Duplication marked audited.',
    )
  })
})

describe('duplication read-only gating', () => {
  it('hides decisions, audit and saves from a read-only user', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(
              200,
              detail(
                [
                  member({ zite_record_id: 'r1', survivor: true }),
                  member({
                    zite_record_id: 'r2',
                    survivor: false,
                  }),
                ],
                { current: { first_name: 'Ann' }, current_row_key: 'r1' },
              ),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: () => {
        const session = useSessionStore()
        session.season = { id: 1, name: '2026', xmas_date: '2026-12-25' }
        session.me = {
          username: 'viewer',
          roles: ['read_only'],
          csrf_token: 't',
        }
      },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="mark-audited"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="undo-audit"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="not-duplicate"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ignore"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="save"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="save-children"]').exists()).toBe(false)
    const firstName = wrapper.get('input[name="first_name"]')
      .element as HTMLInputElement
    expect(firstName.readOnly).toBe(true)
    expect(firstName.value).toBe('Ann')
  })

  it('shows the audit controls to an auditor', async () => {
    mockRoutes([
      (url) =>
        url.includes('/duplications/g1')
          ? jsonResponse(200, detail([member({ zite_record_id: 'r1' })]))
          : undefined,
    ])
    const { wrapper } = await mountRouted(DuplicationDetailView, {
      path: '/registry/duplications/g1',
      setup: seedSeason,
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="mark-audited"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="not-duplicate"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="ignore"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="save"]').exists()).toBe(true)
  })
})
