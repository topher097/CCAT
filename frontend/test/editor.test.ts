import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises } from '@vue/test-utils'

import EntityEditor from '../src/components/EntityEditor.vue'
import { useSessionStore } from '../src/stores/session'
import { autoAdvance } from '../src/composables/useAutoAdvance'
import { bodyOf, headersOf, jsonResponse, mockRoutes, mountRouted } from './helpers'

const CHILD_ROW = {
  zite_record_id: 'c1',
  family_id: 1,
  first_name: 'Ann',
  primary_email: 'ann@example.org',
  dob: '2018-01-01',
  age_reported: 7,
  age_at_xmas: 8,
  gender: 'F',
  special_needs: 'ADHD',
  ignore: false,
  status: 'new',
  clarification_notes: null,
  ai_screening_notes: 'possible duplicate',
}

const CHILD_BASELINE = {
  first_name: 'Ann',
  primary_email: 'ann@example.org',
  dob: '2018-01-01',
  age_reported: 7,
  gender: 'F',
  special_needs: null,
  clarification_notes: null,
  ai_screening_notes: 'possible duplicate',
}

function childDetail(overrides: Record<string, unknown> = {}) {
  return {
    entity: 'child',
    key: 'c1',
    row: CHILD_ROW,
    baseline: CHILD_BASELINE,
    submissions: [],
    status: 'new',
    row_version: 3,
    last_updated_by: 'cmendres',
    last_updated_at: '2026-11-18T10:00:00Z',
    audited_at: null,
    diagnostics: {},
    ...overrides,
  }
}

async function mountEditor(
  entity: 'child' | 'sponsor' | 'family',
  key = 'c1',
  admin = false,
  embedded = false,
) {
  const { wrapper } = await mountRouted(EntityEditor, {
    path: `/registry/${entity === 'child' ? 'children' : entity === 'family' ? 'families' : 'sponsors'}/${key}`,
    props: { entity, entityKey: key, embedded },
    setup: () => {
      const session = useSessionStore()
      session.season = {
        id: 1,
        name: '2026',
        xmas_date: '2026-12-25',
      }
      session.me = {
        username: admin ? 'cmendres' : 'lmboswell',
        roles: admin
          ? ['admin', 'coordinator', 'auditor']
          : ['auditor'],
        csrf_token: 't',
      }
    },
  })
  return wrapper
}

function patchCall(fetchMock: ReturnType<typeof mockRoutes>) {
  return fetchMock.mock.calls.find(
    (call) => (call[1] as RequestInit | undefined)?.method === 'PATCH',
  )
}

beforeEach(() => setActivePinia(createPinia()))

describe('entity editor', () => {
  it('loads a child with baseline, current values and provenance', async () => {
    mockRoutes([
      (url) => (url.includes('/children/c1') ? jsonResponse(200, childDetail()) : undefined),
    ])
    const wrapper = await mountEditor('child')
    await flushPromises()

    expect(wrapper.get('[data-field="first_name"]').text()).toContain('Ann')
    expect(wrapper.text()).toContain('Last updated by')
    expect(wrapper.text()).toContain('cmendres')
    expect(wrapper.text()).toContain('row version 3')
    expect(wrapper.get('[data-testid="age-warning"]').text()).toContain(
      'Age mismatch',
    )
  })

  it('embedded mode loads the row but renders no neighbour chips', async () => {
    const neighbours = {
      previous: { key: 'c0', label: 'Zed' },
      next: { key: 'c2', label: 'Bea' },
    }
    mockRoutes([
      (url) =>
        url.includes('/children/c1')
          ? jsonResponse(200, childDetail(neighbours))
          : undefined,
    ])
    const full = await mountEditor('child')
    await flushPromises()
    expect(full.find('[data-testid="previous-entry"]').exists()).toBe(true)

    const wrapper = await mountEditor('child', 'c1', false, true)
    await flushPromises()
    expect(wrapper.get('[data-field="first_name"]').text()).toContain('Ann')
    expect(wrapper.find('[data-testid="previous-entry"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="next-entry"]').exists()).toBe(false)
  })

  it('sends only touched fields (tri-state) with If-Match', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (!url.includes('/children/c1')) return undefined
        if (init.method === 'PATCH') {
          return jsonResponse(
            200,
            childDetail({
              row: { ...CHILD_ROW, first_name: 'Anna', primary_email: null },
              row_version: 4,
            }),
          )
        }
        return jsonResponse(200, childDetail())
      },
    ])
    const wrapper = await mountEditor('child')
    await flushPromises()

    await wrapper.get('input[name="first_name"]').setValue('Anna')
    await wrapper.get('input[name="primary_email"]').setValue('')
    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()

    const call = patchCall(fetchMock)
    expect(call).toBeDefined()
    expect(bodyOf(call!)).toEqual({
      first_name: 'Anna',
      primary_email: null,
    })
    expect(headersOf(call!)['If-Match']).toBe('3')
    expect(wrapper.get('[data-field="first_name"]').classes()).toContain(
      'diff-changed',
    )
    expect(wrapper.get('[data-testid="save-notice"]').text()).toContain('Saved')
  })

  it('shows special-needs diffs neutrally and serializes the control', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (!url.includes('/children/c1')) return undefined
        if (init.method === 'PATCH') {
          return jsonResponse(
            200,
            childDetail({
              row: { ...CHILD_ROW, special_needs: 'ADHD; Autism' },
              row_version: 4,
            }),
          )
        }
        return jsonResponse(200, childDetail())
      },
    ])
    const wrapper = await mountEditor('child')
    await flushPromises()

    await wrapper.get('input[name="special-needs-Autism"]').setValue(true)

    const row = wrapper.get('[data-field="special_needs"]')
    expect(row.classes()).toContain('diff-neutral')
    expect(row.text()).toContain('not status-relevant')

    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()
    expect(bodyOf(patchCall(fetchMock)!)).toEqual({
      special_needs: 'ADHD; Autism',
    })
  })

  it('keeps edits on 412, shows the winner, and rebases onto the fresh row', async () => {
    let patches = 0
    const fetchMock = mockRoutes([
      (url, init) => {
        if (!url.includes('/children/c1')) return undefined
        if (init.method === 'PATCH') {
          patches += 1
          if (patches === 1) {
            return jsonResponse(412, {
              detail: {
                code: 'stale_version',
                message: 'row version changed',
                entity: 'child',
                key: 'c1',
                current_version: 4,
                row: { ...CHILD_ROW, first_name: 'Bob' },
                last_updated_by: 'lmboswell',
                last_updated_at: '2026-11-18T11:00:00Z',
              },
            })
          }
          return jsonResponse(
            200,
            childDetail({
              row: { ...CHILD_ROW, first_name: 'Anna' },
              row_version: 5,
            }),
          )
        }
        return jsonResponse(200, childDetail())
      },
    ])
    const wrapper = await mountEditor('child')
    await flushPromises()

    await wrapper.get('input[name="first_name"]').setValue('Anna')
    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()

    const panel = wrapper.get('[data-testid="conflict-panel"]')
    expect(panel.text()).toContain('lmboswell')
    expect(panel.text()).toContain('Bob')
    expect(
      (wrapper.get('input[name="first_name"]').element as HTMLInputElement)
        .value,
    ).toBe('Anna')

    await wrapper.get('[data-testid="conflict-rebase"]').trigger('click')
    await flushPromises()

    const calls = fetchMock.mock.calls.filter(
      (call) => (call[1] as RequestInit).method === 'PATCH',
    )
    expect(calls).toHaveLength(2)
    expect(headersOf(calls[1]!)['If-Match']).toBe('4')
    expect(bodyOf(calls[1]!)).toEqual({ first_name: 'Anna' })
    expect(
      (wrapper.get('input[name="first_name"]').element as HTMLInputElement)
        .value,
    ).toBe('Anna')
    expect(wrapper.find('[data-testid="conflict-panel"]').exists()).toBe(false)
  })

  it('reload discards local edits and shows the fresh server row', async () => {
    mockRoutes([
      (url, init) => {
        if (!url.includes('/children/c1')) return undefined
        if (init.method === 'PATCH') {
          return jsonResponse(412, {
            detail: {
              code: 'stale_version',
              message: 'row version changed',
              entity: 'child',
              key: 'c1',
              current_version: 4,
              row: { ...CHILD_ROW, first_name: 'Bob' },
              last_updated_by: 'lmboswell',
              last_updated_at: '2026-11-18T11:00:00Z',
            },
          })
        }
        return jsonResponse(
          200,
          childDetail({ row: { ...CHILD_ROW, first_name: 'Bob' }, row_version: 4 }),
        )
      },
    ])
    const wrapper = await mountEditor('child')
    await flushPromises()

    await wrapper.get('input[name="first_name"]').setValue('Anna')
    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="conflict-reload"]').trigger('click')
    await flushPromises()

    expect(
      (wrapper.get('input[name="first_name"]').element as HTMLInputElement)
        .value,
    ).toBe('Bob')
    expect(wrapper.find('[data-testid="conflict-panel"]').exists()).toBe(false)
  })

  it('warns that an orphan child cannot be audited', async () => {
    mockRoutes([
      (url) =>
        url.includes('/children/c1')
          ? jsonResponse(
              200,
              childDetail({
                row: { ...CHILD_ROW, family_id: null, age_reported: null },
              }),
            )
          : undefined,
    ])
    const wrapper = await mountEditor('child')
    await flushPromises()
    expect(wrapper.get('[data-testid="orphan-warning"]').text()).toContain(
      'Audited status stays disabled',
    )
    expect(
      (wrapper.get('[data-testid="mark-audited"]').element as HTMLButtonElement)
        .disabled,
    ).toBe(true)
  })

  it('shows the angel id, the family child count and the family link', async () => {
    mockRoutes([
      (url) =>
        url.includes('/children/c1')
          ? jsonResponse(
              200,
              childDetail({
                row: {
                  ...CHILD_ROW,
                  angel_id: '1A',
                  family_child_count: 2,
                },
              }),
            )
          : undefined,
    ])
    const wrapper = await mountEditor('child')
    await flushPromises()

    const block = wrapper.get('[data-testid="child-identity"]')
    expect(block.text()).toContain('Angel ID:')
    expect(block.text()).toContain('1A')
    expect(block.text()).toContain('Children in family: 2')
    const link = wrapper
      .findAllComponents({ name: 'RouterLinkStub' })
      .find((candidate) => String(candidate.props('to')).startsWith('/registry/families/'))
    expect(link!.props('to')).toBe('/registry/families/1')
  })

  it('blocks auditing a row whose duplicate group still awaits audit', async () => {
    mockRoutes([
      (url) =>
        url.includes('/children/c1')
          ? jsonResponse(
              200,
              childDetail({
                row: {
                  ...CHILD_ROW,
                  duplicate_pending: true,
                  duplicate_group_id: 'g7',
                },
              }),
            )
          : undefined,
    ])
    const wrapper = await mountEditor('child')
    await flushPromises()

    expect(
      wrapper.get('[data-testid="duplicate-pending-warning"]').text(),
    ).toContain('has not been audited')
    const link = wrapper
      .findAllComponents({ name: 'RouterLinkStub' })
      .find((candidate) => String(candidate.props('to')).startsWith('/registry/duplications/'))
    expect(link!.props('to')).toBe('/registry/duplications/g7')
    expect(
      (wrapper.get('[data-testid="mark-audited"]').element as HTMLButtonElement)
        .disabled,
    ).toBe(true)
  })

  it('names the duplicate group when the server refuses to audit', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (!url.includes('/children/c1')) return undefined
        if (init.method === 'PATCH') {
          return jsonResponse(409, {
            detail: {
              code: 'duplicate_pending',
              message: 'duplicate group not audited',
            },
          })
        }
        return jsonResponse(
          200,
          childDetail({ row: { ...CHILD_ROW, duplicate_group_id: 'g7' } }),
        )
      },
    ])
    const wrapper = await mountEditor('child')
    await flushPromises()

    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await flushPromises()

    expect(patchCall(fetchMock)).toBeDefined()
    expect(wrapper.get('[data-testid="save-error"]').text()).toContain(
      'duplicate group g7',
    )
    expect(wrapper.find('[data-testid="conflict-panel"]').exists()).toBe(false)
  })

  it('marks the row audited together with the pending edits', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (!url.includes('/children/c1')) return undefined
        if (init.method === 'PATCH') {
          return jsonResponse(
            200,
            childDetail({
              row: { ...CHILD_ROW, first_name: 'Anna', status: 'audited' },
              status: 'audited',
              row_version: 4,
            }),
          )
        }
        return jsonResponse(200, childDetail())
      },
    ])
    const wrapper = await mountEditor('child', 'c1', true)
    await flushPromises()

    await wrapper.get('input[name="first_name"]').setValue('Anna')
    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    expect(wrapper.get('[role="dialog"]').text()).toContain('Unsaved changes')
    // Nothing is patched until the auditor chooses.
    expect(patchCall(fetchMock)).toBeUndefined()

    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    const call = patchCall(fetchMock)
    expect(bodyOf(call!)).toEqual({ first_name: 'Anna', status: 'audited' })
    expect(headersOf(call!)['If-Match']).toBe('3')
    expect(wrapper.get('[data-testid="mark-audited"]').text()).toContain(
      'Undo audit',
    )
    expect(wrapper.get('[data-testid="save-notice"]').text()).toContain(
      'Marked audited',
    )
  })

  it('marks a clean row audited straight away', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (!url.includes('/children/c1')) return undefined
        if (init.method === 'PATCH') {
          return jsonResponse(
            200,
            childDetail({
              row: { ...CHILD_ROW, status: 'audited' },
              status: 'audited',
              row_version: 4,
            }),
          )
        }
        return jsonResponse(200, childDetail())
      },
    ])
    const wrapper = await mountEditor('child')
    await flushPromises()

    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(bodyOf(patchCall(fetchMock)!)).toEqual({ status: 'audited' })
  })

  it('marks the stored values audited when the auditor discards edits', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (!url.includes('/children/c1')) return undefined
        if (init.method === 'PATCH') {
          return jsonResponse(
            200,
            childDetail({
              row: { ...CHILD_ROW, status: 'audited' },
              status: 'audited',
              row_version: 4,
            }),
          )
        }
        return jsonResponse(200, childDetail())
      },
    ])
    const wrapper = await mountEditor('child')
    await flushPromises()

    await wrapper.get('input[name="first_name"]').setValue('Anna')
    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await wrapper.get('[data-testid="alternate"]').trigger('click')
    await flushPromises()

    expect(bodyOf(patchCall(fetchMock)!)).toEqual({ status: 'audited' })
  })

  it('patches nothing when the unsaved-changes dialog is cancelled', async () => {
    const fetchMock = mockRoutes([
      (url) => (url.includes('/children/c1') ? jsonResponse(200, childDetail()) : undefined),
    ])
    const wrapper = await mountEditor('child')
    await flushPromises()

    await wrapper.get('input[name="first_name"]').setValue('Anna')
    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await wrapper
      .findAll('[role="dialog"] button')
      .find((button) => button.text() === 'Cancel')!
      .trigger('click')
    await flushPromises()

    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(
      fetchMock.mock.calls.filter(
        (call) => (call[1] as RequestInit).method === 'PATCH',
      ),
    ).toHaveLength(0)
  })

  it('locks an audited row for a non-admin', async () => {
    mockRoutes([
      (url) =>
        url.includes('/children/c1')
          ? jsonResponse(
              200,
              childDetail({
                row: { ...CHILD_ROW, status: 'audited' },
                status: 'audited',
              }),
            )
          : undefined,
    ])
    const wrapper = await mountEditor('child')
    await flushPromises()

    expect(wrapper.get('[data-testid="audited-lock"]').text()).toContain(
      'values are final',
    )
    expect(wrapper.find('[data-testid="mark-audited"]').exists()).toBe(false)
    expect(
      (wrapper.get('input[name="first_name"]').element as HTMLInputElement)
        .disabled,
    ).toBe(true)
    expect(
      (
        wrapper.get('textarea[name="clarification_notes"]')
          .element as HTMLTextAreaElement
      ).disabled,
    ).toBe(true)
    expect(
      (wrapper.get('[data-testid="save"]').element as HTMLButtonElement)
        .disabled,
    ).toBe(true)
    const headerSave = wrapper
      .findAll('button')
      .find((button) => button.text() === 'Save changes')
    expect((headerSave!.element as HTMLButtonElement).disabled).toBe(true)
    expect(
      (wrapper.get('[data-testid="ignore-toggle"]').element as HTMLButtonElement)
        .disabled,
    ).toBe(true)
  })

  it('reports an audited-row refusal on save', async () => {
    mockRoutes([
      (url, init) => {
        if (!url.includes('/children/c1')) return undefined
        if (init.method === 'PATCH') {
          return jsonResponse(409, {
            detail: {
              code: 'row_audited',
              message: 'this row is audited; its values are final',
            },
          })
        }
        return jsonResponse(200, childDetail())
      },
    ])
    const wrapper = await mountEditor('child')
    await flushPromises()

    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="save-error"]').text()).toContain(
      'values are final',
    )
  })

  it('reports the admin-only refusal when the server refuses an undo', async () => {
    mockRoutes([
      (url, init) => {
        if (!url.includes('/children/c1')) return undefined
        if (init.method === 'PATCH') {
          return jsonResponse(403, {
            detail: {
              code: 'admin_required',
              message: 'only an admin may undo an audit',
            },
          })
        }
        return jsonResponse(
          200,
          childDetail({
            row: { ...CHILD_ROW, status: 'audited' },
            status: 'audited',
          }),
        )
      },
    ])
    // The demo admin still gets the server's refusal; the message path is shared.
    const wrapper = await mountEditor('child', 'c1', true)
    await flushPromises()

    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="save-error"]').text()).toContain(
      'Only an admin may undo an audit',
    )
  })

  it('undoes an audit', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (!url.includes('/children/c1')) return undefined
        if (init.method === 'PATCH') {
          return jsonResponse(
            200,
            childDetail({
              row: { ...CHILD_ROW, status: 'new' },
              status: 'new',
              row_version: 4,
            }),
          )
        }
        return jsonResponse(
          200,
          childDetail({
            row: { ...CHILD_ROW, status: 'audited' },
            status: 'audited',
          }),
        )
      },
    ])
    const wrapper = await mountEditor('child', 'c1', true)
    await flushPromises()

    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await flushPromises()

    expect(bodyOf(patchCall(fetchMock)!)).toEqual({ status: 'new' })
    expect(wrapper.get('[data-testid="mark-audited"]').text()).toContain(
      'Mark audited',
    )
  })
})

const SPONSOR_ROW = {
  sponsor_id: 10,
  first_name: 'Ada',
  last_name: 'Lovelace',
  email: 'ada@example.org',
  status: 'new',
  ignore: false,
  clarification_notes: null,
}

function sponsorDetail(overrides: Record<string, unknown> = {}) {
  return {
    entity: 'sponsor',
    key: '10',
    row: SPONSOR_ROW,
    baseline: { first_name: 'Ada', email: 'ada@example.org' },
    submissions: [],
    status: 'new',
    row_version: 3,
    last_updated_by: 'cmendres',
    last_updated_at: '2026-11-18T10:00:00Z',
    audited_at: null,
    diagnostics: {},
    ...overrides,
  }
}

describe('ignore / unignore', () => {
  it('shows the email, address and phone validation status', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/sponsors/10')
          ? jsonResponse(
              200,
              sponsorDetail({
                diagnostics: {
                  email_status: 'valid',
                  address_status: null,
                  phone_status: 'valid',
                  phone_secondary_status: 'invalid',
                },
              }),
            )
          : url.includes('/diagnostics/checks/sponsor/10')
            ? jsonResponse(200, {
                email: [],
                address: [],
                phone: [],
              })
            : undefined,
    ])
    const wrapper = await mountEditor('sponsor', '10')
    await flushPromises()

    const panel = wrapper.get('[data-testid="validation-status"]')
    expect(panel.text()).toContain('email: valid')
    expect(panel.text()).not.toContain('address:')
    expect(panel.text()).toContain('phone: valid')
    expect(panel.text()).toContain('phone 2: invalid')
    const badges = panel.findAll('.badge')
    expect(badges[1]!.classes()).toContain('check-ok')
    expect(badges[2]!.classes()).toContain('check-bad')
    // The badges are clickable and open the check-info popup.
    await badges[1]!.trigger('click')
    await flushPromises()
    expect(
      wrapper.get('[data-testid="checks-popup"]').text(),
    ).toContain('Phone (Twilio)')
    expect(
      fetchMock.mock.calls.some(([url]) =>
        String(url).includes('/diagnostics/checks/sponsor/10'),
      ),
    ).toBe(true)
  })

  it('requires an explicit destructive confirmation and sends expected_version', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (!url.includes('/sponsors/10')) return undefined
        if (init.method === 'POST' && url.endsWith('/ignore')) {
          return jsonResponse(
            200,
            sponsorDetail({
              row: { ...SPONSOR_ROW, ignore: true, status: 'ignored' },
              row_version: 4,
            }),
          )
        }
        if (init.method === 'POST' && url.endsWith('/unignore')) {
          return jsonResponse(
            200,
            sponsorDetail({ row: { ...SPONSOR_ROW }, row_version: 5 }),
          )
        }
        return jsonResponse(200, sponsorDetail())
      },
    ])
    const wrapper = await mountEditor('sponsor', '10')
    await flushPromises()

    await wrapper.get('[data-testid="ignore-toggle"]').trigger('click')
    expect(wrapper.get('[role="dialog"]').text()).toContain(
      'destroys this row',
    )
    // Cancel does not call the API.
    await wrapper
      .findAll('[role="dialog"] button')
      .find((button) => button.text() === 'Cancel')!
      .trigger('click')
    expect(
      fetchMock.mock.calls.filter(
        (call) => (call[1] as RequestInit).method === 'POST',
      ),
    ).toHaveLength(0)

    await wrapper.get('[data-testid="ignore-toggle"]').trigger('click')
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    const ignoreCall = fetchMock.mock.calls.find((call) =>
      String(call[0]).endsWith('/ignore'),
    )
    expect(bodyOf(ignoreCall!)).toEqual({
      confirm: true,
      expected_version: 3,
    })
    expect(wrapper.get('[data-testid="ignore-toggle"]').text()).toContain(
      'Un-ignore',
    )
    expect(wrapper.get('[data-testid="ignore-toggle"]').text()).toContain(
      'restores raw values',
    )

    await wrapper.get('[data-testid="ignore-toggle"]').trigger('click')
    expect(wrapper.get('[role="dialog"]').text()).toContain(
      'previous adjudicated edits',
    )
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    const unignoreCall = fetchMock.mock.calls.find((call) =>
      String(call[0]).endsWith('/unignore'),
    )
    expect(bodyOf(unignoreCall!)).toEqual({
      confirm: true,
      expected_version: 4,
    })
  })
})

describe('sponsor assigned angel ID', () => {
  it('offers the assigned angel ID and round-trips a corrected claim', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (!url.includes('/sponsors/10')) return undefined
        if (init.method === 'PATCH') {
          return jsonResponse(
            200,
            sponsorDetail({
              row: { ...SPONSOR_ROW, prior_assigned_angel_ids: '12A, 12B' },
              baseline: { prior_assigned_angel_ids: '12A' },
              row_version: 4,
            }),
          )
        }
        return jsonResponse(
          200,
          sponsorDetail({
            row: { ...SPONSOR_ROW, prior_assigned_angel_ids: '12A' },
            baseline: { prior_assigned_angel_ids: '12A' },
          }),
        )
      },
    ])
    const wrapper = await mountEditor('sponsor', '10')
    await flushPromises()

    expect(wrapper.get('[data-field="prior_assigned_angel_ids"]').text()).toContain(
      'Assigned angel ID',
    )
    const field = wrapper.get('textarea[name="prior_assigned_angel_ids"]')
    expect((field.element as HTMLTextAreaElement).value).toBe('12A')

    await field.setValue('12A, 12B')
    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()

    expect(bodyOf(patchCall(fetchMock)!)).toEqual({
      prior_assigned_angel_ids: '12A, 12B',
    })
    expect(
      (wrapper.get('textarea[name="prior_assigned_angel_ids"]').element as HTMLTextAreaElement)
        .value,
    ).toBe('12A, 12B')
  })
})

describe('sponsor boolean fields', () => {
  it('renders elevated budget and physical packet and patches them as booleans', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (!url.includes('/sponsors/10')) return undefined
        if (init.method === 'PATCH') {
          return jsonResponse(
            200,
            sponsorDetail({
              row: { ...SPONSOR_ROW, elevated_budget: true, physical_packet: false },
              baseline: { elevated_budget: true, physical_packet: false },
              row_version: 4,
            }),
          )
        }
        return jsonResponse(
          200,
          sponsorDetail({
            row: { ...SPONSOR_ROW, elevated_budget: null, physical_packet: true },
            baseline: { elevated_budget: null, physical_packet: true },
          }),
        )
      },
    ])
    const wrapper = await mountEditor('sponsor', '10')
    await flushPromises()

    const elevated = wrapper.get('input[name="elevated_budget"]')
    const packet = wrapper.get('input[name="physical_packet"]')
    expect(wrapper.get('[data-field="elevated_budget"]').text()).toContain('Elevated budget')
    expect(wrapper.get('[data-field="physical_packet"]').text()).toContain('Physical packet')
    // Unset (null) reads as unchecked and is not a pending change.
    expect((elevated.element as HTMLInputElement).checked).toBe(false)
    expect((packet.element as HTMLInputElement).checked).toBe(true)
    expect(wrapper.find('[data-field="elevated_budget"] [data-testid="diff-marker"]').exists()).toBe(false)

    await elevated.setValue(true)
    await packet.setValue(false)
    await wrapper.get('[data-testid="save"]').trigger('click')
    await flushPromises()

    expect(bodyOf(patchCall(fetchMock)!)).toEqual({
      elevated_budget: true,
      physical_packet: false,
    })
    expect((wrapper.get('input[name="elevated_budget"]').element as HTMLInputElement).checked).toBe(true)
  })

  it('does not flag an untouched null as differing from a false baseline', async () => {
    mockRoutes([
      (url) =>
        url.includes('/sponsors/10')
          ? jsonResponse(
              200,
              sponsorDetail({
                row: { ...SPONSOR_ROW, elevated_budget: false },
                baseline: { elevated_budget: null },
              }),
            )
          : undefined,
    ])
    const wrapper = await mountEditor('sponsor', '10')
    await flushPromises()
    expect(wrapper.find('[data-field="elevated_budget"] [data-testid="diff-marker"]').exists()).toBe(false)
  })
})

describe('progress to next on audit', () => {
  /** Reset the module-singleton flag so tests never leak state. */
  beforeEach(() => {
    autoAdvance.value = true
  })

  /** Mount with a next-neighbour and a PATCH that audits the row. */
  async function mountWithNext(options: { admin?: boolean } = {}) {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (url.includes('/children/c1')) {
          if (init.method === 'PATCH') {
            return jsonResponse(
              200,
              childDetail({
                row: { ...CHILD_ROW, status: 'audited' },
                status: 'audited',
                row_version: 4,
                next: { key: 'c2', label: 'Bob', angel_id: '1B' },
              }),
            )
          }
          return jsonResponse(
            200,
            childDetail({
              next: { key: 'c2', label: 'Bob', angel_id: '1B' },
            }),
          )
        }
        return undefined
      },
    ])
    const { wrapper, router } = await mountRouted(EntityEditor, {
      path: '/registry/children/c1',
      props: { entity: 'child', entityKey: 'c1' },
      setup: () => {
        useSessionStore().season = {
          id: 1,
          name: '2026',
          xmas_date: '2026-12-25',
        }
        if (options.admin) {
          useSessionStore().me = {
            username: 'cmendres',
            roles: ['admin', 'coordinator', 'auditor'],
            csrf_token: 't',
          }
        } else {
          useSessionStore().me = {
            username: 'lmboswell',
            roles: ['auditor'],
            csrf_token: 't',
          }
        }
      },
    })
    await flushPromises()
    return { wrapper, router, fetchMock }
  }

  it('shows the neighbour angel ids in the prev/next chips', async () => {
    const { wrapper } = await mountWithNext()

    expect(wrapper.get('[data-testid="next-entry"]').text()).toContain(
      'Angel 1B',
    )
  })

  it('advances to the next entry after marking audited', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const { wrapper, router, fetchMock } = await mountWithNext()

    await wrapper.get('[data-testid="mark-audited-bottom"]').trigger('click')
    await flushPromises()

    expect(bodyOf(patchCall(fetchMock)!)).toEqual({ status: 'audited' })
    expect(router.currentRoute.value.path).toBe('/registry/children/c2')
    expect(confirm).not.toHaveBeenCalled()
    confirm.mockRestore()
  })

  it('stays when the checkbox is unchecked', async () => {
    const { wrapper, router, fetchMock } = await mountWithNext()

    const box = wrapper.get(
      '[data-testid="auto-advance"] input[type="checkbox"]',
    )
    expect((box.element as HTMLInputElement).checked).toBe(true)
    await box.setValue(false)
    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await flushPromises()

    expect(bodyOf(patchCall(fetchMock)!)).toEqual({ status: 'audited' })
    expect(router.currentRoute.value.path).toBe('/registry/children/c1')
  })

  it('stays on the last entry and never advances on a conflict', async () => {
    const fetchMock = mockRoutes([
      (url, init) => {
        if (url.includes('/children/c1')) {
          if (init.method === 'PATCH') {
            return jsonResponse(412, {
              detail: {
                code: 'stale_version',
                message: 'row version changed',
                entity: 'child',
                key: 'c1',
                current_version: 9,
                row: { ...CHILD_ROW, first_name: 'Bob' },
                last_updated_by: 'lmboswell',
                last_updated_at: '2026-11-18T11:00:00Z',
              },
            })
          }
          return jsonResponse(200, childDetail())
        }
        return undefined
      },
    ])
    const { wrapper, router } = await mountRouted(EntityEditor, {
      path: '/registry/children/c1',
      props: { entity: 'child', entityKey: 'c1' },
      setup: () => {
        const session = useSessionStore()
        session.season = {
          id: 1,
          name: '2026',
          xmas_date: '2026-12-25',
        }
        session.me = {
          username: 'lmboswell',
          roles: ['auditor'],
          csrf_token: 't',
        }
      },
    })
    await flushPromises()

    // Last entry: no next, mark audited keeps the editor in place.
    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await flushPromises()
    expect(bodyOf(patchCall(fetchMock)!)).toEqual({ status: 'audited' })
    expect(router.currentRoute.value.path).toBe('/registry/children/c1')

    // A stale version (conflict) aborts the advance too.
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    await wrapper.get('input[name="first_name"]').setValue('Anna')
    await wrapper.get('[data-testid="mark-audited"]').trigger('click')
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/registry/children/c1')
    expect(wrapper.find('[data-testid="conflict-panel"]').exists()).toBe(true)
    confirm.mockRestore()
  })

  it('never advances in embedded popups', async () => {
    mockRoutes([
      (url, init) => {
        if (url.includes('/children/c1')) {
          if (init.method === 'PATCH') {
            return jsonResponse(
              200,
              childDetail({
                row: { ...CHILD_ROW, status: 'audited' },
                status: 'audited',
                row_version: 4,
                next: { key: 'c2', label: 'Bob', angel_id: '1B' },
              }),
            )
          }
          return jsonResponse(200, childDetail())
        }
        return undefined
      },
    ])
    const { wrapper, router } = await mountRouted(EntityEditor, {
      path: '/registry/children/c1',
      props: { entity: 'child', entityKey: 'c1', embedded: true },
      setup: () => {
        useSessionStore().season = {
          id: 1,
          name: '2026',
          xmas_date: '2026-12-25',
        }
      },
    })
    await flushPromises()

    // Embedded renders no auto-advance checkbox and no neighbour chips.
    expect(wrapper.find('[data-testid="auto-advance"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="next-entry"]').exists()).toBe(false)
    expect(router.currentRoute.value.path).toBe('/registry/children/c1')
  })

  it('hides the write controls from a read-only user but keeps the values', async () => {
    mockRoutes([
      (url) =>
        url.includes('/children/c1') ? jsonResponse(200, childDetail()) : undefined,
    ])
    const { wrapper } = await mountRouted(EntityEditor, {
      path: '/registry/children/c1',
      props: { entity: 'child', entityKey: 'c1' },
      setup: () => {
        const session = useSessionStore()
        session.season = {
          id: 1,
          name: '2026',
          xmas_date: '2026-12-25',
        }
        session.me = {
          username: 'viewer',
          roles: ['read_only'],
          csrf_token: 't',
        }
      },
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="editor-readonly"]').text()).toContain(
      'Read-only',
    )
    expect(wrapper.find('[data-testid="save"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="mark-audited"]').exists()).toBe(false)
    expect(
      wrapper.find('[data-testid="mark-audited-bottom"]').exists(),
    ).toBe(false)
    expect(wrapper.find('[data-testid="ignore-toggle"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="mark-duplicate"]').exists()).toBe(false)
    const firstName = wrapper.get('input[name="first_name"]')
      .element as HTMLInputElement
    expect(firstName.disabled).toBe(true)
    expect(firstName.value).toBe('Ann')
  })
})
