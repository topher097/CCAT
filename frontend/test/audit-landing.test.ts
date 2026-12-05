import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises } from '@vue/test-utils'

import AuditLandingView from '../src/views/AuditLandingView.vue'
import AuditNavCard from '../src/components/AuditNavCard.vue'
import { useSessionStore } from '../src/stores/session'
import { jsonResponse, mockRoutes, mountRouted } from './helpers'

const OVERVIEW = {
  season: '2026',
  entities: {
    child: {
      total: 12,
      by_status: {
        new: 5,
        in_progress: 2,
        needs_clarification: 1,
        ignored: 1,
        audited: 3,
      },
      ignored: 1,
      orphans: 2,
      raw_missing: 0,
      pending_ai: 4,
      generated: 1,
      assigned: 0,
    },
    family: {
      total: 3,
      by_status: { new: 2, audited: 1 },
      ignored: 0,
      orphans: 0,
      raw_missing: 1,
      pending_ai: 0,
      generated: 0,
      assigned: 1,
    },
    sponsor: {
      total: 2,
      by_status: { new: 1, audited: 1 },
      ignored: 0,
      orphans: 0,
      raw_missing: 0,
      pending_ai: 0,
      generated: 0,
      assigned: 2,
    },
    duplication: {
      total: 4,
      by_status: { pending: 2, resolved: 1, audited: 1 },
    },
  },
  diagnostics: {
    duplicate_groups: 3,
    dob_conflicts: 1,
    email_checks: 9,
    address_checks: 4,
  },
  artifacts: {},
  last_jobs: {},
  data_revision: '2026-11-01T10:00:00Z',
}

async function mountLanding(roles?: string[], path = '/registry') {
  return mountRouted(AuditLandingView, {
    path,
    setup: () => {
      useSessionStore().season = { id: 1, name: '2026', xmas_date: '2026-12-25' }
      if (roles) {
        useSessionStore().me = { username: 'u', roles, csrf_token: 'csrf' }
      }
    },
  })
}

function mockOverview() {
  mockRoutes([
    (url) =>
      url.includes('/overview') ? jsonResponse(200, OVERVIEW) : undefined,
    (url) =>
      url.includes('/diagnostics/')
        ? jsonResponse(200, [])
        : undefined,
  ])
}

beforeEach(() => setActivePinia(createPinia()))

describe('audit landing', () => {
  it('offers one card per audit section with that section progress', async () => {
    mockOverview()
    const { wrapper } = await mountLanding()
    await flushPromises()

    const sections = wrapper.get('[data-testid="audit-sections"]')
    const text = sections.text()
    expect(text).toContain('Children')
    expect(text).toContain('Families')
    expect(text).toContain('Sponsors')
    expect(text).toContain('Duplications')
    // The children's progress: 12 rows, 3 audited.
    expect(text).toContain('12')
    expect(text).toContain('audited')
    // The duplicate groups carry their own status vocabulary.
    expect(text).toContain('pending')
    expect(text).toContain('resolved')
  })

  it('counts valid rows, not ignored ones, as each card total', async () => {
    mockOverview()
    const { wrapper } = await mountLanding()
    await flushPromises()

    const cards = wrapper.findAllComponents(AuditNavCard)
    const child = cards.find((card) => card.props('label') === 'Children')!
    // 12 rows, 1 ignored: 11 valid shown big, 12 muted.
    expect(child.props('valid')).toBe(11)
    expect(child.props('total')).toBe(12)
    expect(child.get('.audit-nav-card-total').text()).toBe('11')
    expect(child.text()).toContain('12 total rows')
    expect(child.get('.audit-nav-card-progress-text').text()).toContain(
      '3 audited of 12',
    )

    // Duplications have no ignored bucket: every row is valid.
    const duplication = cards.find(
      (card) => card.props('label') === 'Duplications',
    )!
    expect(duplication.props('valid')).toBe(4)
    expect(duplication.props('total')).toBe(4)
    expect(duplication.get('.audit-nav-card-total').text()).toBe('4')
    expect(duplication.text()).toContain('4 total groups')
    // Resolved and audited both count as done; only pending is outstanding.
    expect(duplication.props('done')).toBe(2)
    expect(duplication.props('doneLabel')).toBe('done')
    expect(
      duplication.get('.audit-nav-card-progress-text').text(),
    ).toContain('2 done of 4')
  })

  it('links each card to its audit section', async () => {
    mockOverview()
    const { wrapper } = await mountLanding()
    await flushPromises()

    const targets = wrapper
      .findAllComponents({ name: 'RouterLinkStub' })
      .map((link) => link.props('to'))
    expect(targets).toContain('/registry/children')
    expect(targets).toContain('/registry/families')
    expect(targets).toContain('/registry/sponsors')
    expect(targets).toContain('/registry/duplications')
  })

  it('offers the acquire and screen runs to coordinators and admins only', async () => {
    mockOverview()

    const coordinatorView = await mountLanding(['coordinator'])
    await flushPromises()
    expect(
      coordinatorView.wrapper.find('[data-testid="registry-pipeline"]').exists(),
    ).toBe(true)
    // Collapsed to their titles until the user opens a card.
    const toggles = coordinatorView.wrapper.findAll(
      '[data-testid="run-toggle"]',
    )
    // The chevron glyph rides along with the title text.
    expect(toggles.map((toggle) => toggle.text().replace(/[▸▾]$/, '').trim())).toEqual(
      ['Acquire data', 'Screen data'],
    )
    expect(
      coordinatorView.wrapper.find('input[name="test"]').exists(),
    ).toBe(false)
    // The screen card carries the test-mode option; uncollapse it.
    await toggles[1]!.trigger('click')
    expect(
      coordinatorView.wrapper.find('input[name="test"]').exists(),
    ).toBe(true)

    const adminView = await mountLanding(['admin'])
    await flushPromises()
    expect(
      adminView.wrapper.find('[data-testid="registry-pipeline"]').exists(),
    ).toBe(true)

    const auditorView = await mountLanding(['auditor'])
    await flushPromises()
    expect(
      auditorView.wrapper.find('[data-testid="registry-pipeline"]').exists(),
    ).toBe(false)

    const readOnlyView = await mountLanding(['read_only'])
    await flushPromises()
    expect(
      readOnlyView.wrapper.find('[data-testid="registry-pipeline"]').exists(),
    ).toBe(false)
  })
})

describe('registry search', () => {
  const SEARCH_ROWS = {
    items: [
      {
        entity: 'family',
        key: '42',
        label: 'Doe family',
        status: 'audited',
        family_size: 3,
        sponsored: true,
        ignore: false,
      },
      {
        entity: 'child',
        key: 'z-1',
        label: 'Jane Doe',
        status: 'new',
        family_size: 3,
        sponsored: false,
        ignore: false,
      },
      {
        entity: 'sponsor',
        key: '77',
        label: 'Smith, John',
        status: 'in_progress',
        sponsored: true,
        ignore: false,
      },
    ],
    total: 3,
    page: 1,
    page_size: 50,
  }

  function mockSearch(
    rows: unknown = SEARCH_ROWS,
  ): { urls: string[]; reset: () => void } {
    const urls: string[] = []
    mockRoutes([
      (url) => {
        if (!url.includes('/search')) return undefined
        urls.push(url)
        return jsonResponse(200, rows)
      },
      (url) =>
        url.includes('/overview') ? jsonResponse(200, OVERVIEW) : undefined,
    ])
    return { urls, reset: () => (urls.length = 0) }
  }

  it('does not search until the user asks', async () => {
    const { urls } = mockSearch()
    const { wrapper } = await mountLanding()
    await flushPromises()

    expect(urls).toHaveLength(0)
    expect(wrapper.find('[data-testid="registry-results"]').exists()).toBe(false)
  })

  it('searches across entity kinds and links every row to its detail page', async () => {
    const { urls } = mockSearch()
    const { wrapper } = await mountLanding()
    await flushPromises()

    await wrapper.get('input[name="q"]').setValue('doe')
    await wrapper.get('[data-testid="registry-search-form"] button[type="submit"]').trigger(
      'submit',
    )
    await flushPromises()

    expect(urls).toHaveLength(1)
    const params = new URL(String(urls[0]!), 'http://localhost').searchParams
    expect(params.get('q')).toBe('doe')

    const links = wrapper
      .findAllComponents({ name: 'RouterLinkStub' })
      .map((link) => String(link.props('to')))
    expect(links).toContain('/registry/families/42')
    expect(links).toContain('/registry/children/z-1')
    expect(links).toContain('/registry/sponsors/77')
    expect(wrapper.get('[data-testid="registry-total"]').text()).toContain('3')
  })

  it('serializes the filters into the search request', async () => {
    const { urls } = mockSearch()
    const { wrapper } = await mountLanding()
    await flushPromises()

    await wrapper.get('input[name="q"]').setValue('smith')
    await flushPromises()
    urls.length = 0

    // Type filter: families/children/sponsors scoping.
    const selects = wrapper.findAll('form.filters select')
    await selects[0]!.setValue('child')
    await selects[1]!.setValue('audited')
    await selects[2]!.setValue('hancock')
    await selects[3]!.setValue('yes')
    await selects[4]!.setValue('no')
    await flushPromises()

    expect(urls).toHaveLength(5)
    const params = new URL(String(urls.at(-1)!), 'http://localhost').searchParams
    expect(params.get('entity')).toBe('child')
    expect(params.get('status')).toBe('audited')
    expect(params.get('location')).toBe('hancock')
    expect(params.get('ignore')).toBe('true')
    expect(params.get('sponsored')).toBe('false')
  })

  it('pages with Next and announces the page', async () => {
    const { urls } = mockSearch({ ...SEARCH_ROWS, total: 60 })
    const { wrapper } = await mountLanding()
    await flushPromises()

    await wrapper.get('input[name="q"]').setValue('doe')
    await wrapper
      .get('[data-testid="registry-search-form"] button[type="submit"]')
      .trigger('submit')
    await flushPromises()

    const next = wrapper
      .findAll('.pagination button')
      .find((button) => button.text() === 'Next')!
    await next.trigger('click')
    await flushPromises()

    const params = new URL(String(urls.at(-1)!), 'http://localhost').searchParams
    expect(params.get('page')).toBe('2')
    expect(wrapper.get('[data-testid="registry-page"]').text()).toContain(
      'Page 2 of 2',
    )
  })

  it('clears the results when the query is cleared and submitted', async () => {
    const { urls } = mockSearch()
    const { wrapper } = await mountLanding()
    await flushPromises()

    await wrapper.get('input[name="q"]').setValue('doe')
    await wrapper
      .get('[data-testid="registry-search-form"] button[type="submit"]')
      .trigger('submit')
    await flushPromises()
    expect(wrapper.find('[data-testid="registry-results"]').exists()).toBe(true)

    await wrapper.get('input[name="q"]').setValue('')
    await wrapper
      .get('[data-testid="registry-search-form"] button[type="submit"]')
      .trigger('submit')
    await flushPromises()

    expect(urls).toHaveLength(1)
    expect(wrapper.find('[data-testid="registry-results"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="registry-total"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="registry-hint"]').exists()).toBe(true)
  })

  it('re-requests the last page when the URL points past the end', async () => {
    const urls: string[] = []
    const row = SEARCH_ROWS.items[0]!
    mockRoutes([
      (url) => {
        if (!url.includes('/search')) return undefined
        urls.push(url)
        const page = Number(
          new URL(url, 'http://localhost').searchParams.get('page') ?? 1,
        )
        return jsonResponse(
          200,
          page === 5
            ? { items: [], total: 7, page, page_size: 50 }
            : { items: [row], total: 7, page, page_size: 50 },
        )
      },
      (url) =>
        url.includes('/overview') ? jsonResponse(200, OVERVIEW) : undefined,
    ])

    const { wrapper } = await mountLanding(undefined, '/registry?q=doe&page=5')
    await flushPromises()
    await flushPromises()

    expect(urls).toHaveLength(2)
    expect(
      new URL(urls[1]!, 'http://localhost').searchParams.get('page'),
    ).toBe('1')
    expect(wrapper.find('[data-testid="registry-results"]').exists()).toBe(true)
  })

  it('renders an empty state and shows the pagination only when needed', async () => {
    mockSearch({ items: [], total: 0, page: 1, page_size: 50 })
    const { wrapper } = await mountLanding()
    await flushPromises()

    await wrapper.get('input[name="q"]').setValue('nothing')
    await wrapper
      .get('[data-testid="registry-search-form"] button[type="submit"]')
      .trigger('submit')
    await flushPromises()

    expect(wrapper.get('[data-testid="registry-empty"]').text()).toContain(
      'Nothing',
    )
    expect(wrapper.find('[data-testid="registry-page"]').exists()).toBe(false)
  })
})
