import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises } from '@vue/test-utils'

import ChildDetailView from '../src/views/ChildDetailView.vue'
import FamilyDetailView from '../src/views/FamilyDetailView.vue'
import SponsorDetailView from '../src/views/SponsorDetailView.vue'
import AuditListView from '../src/views/AuditListView.vue'
import AuditBackLink from '../src/components/AuditBackLink.vue'
import AuditNavCard from '../src/components/AuditNavCard.vue'
import { useSessionStore } from '../src/stores/session'
import { jsonResponse, mockRoutes, mountRouted } from './helpers'

function seedSeason() {
  useSessionStore().season = { id: 1, name: '2026', xmas_date: '2026-12-25' }
}

function entityDetail(key: string, neighbours: Record<string, unknown> = {}) {
  return {
    entity: 'child',
    key,
    row: { zite_record_id: key, first_name: 'Kid', status: 'new' },
    baseline: {},
    submissions: [],
    status: 'new',
    row_version: 1,
    last_updated_by: null,
    last_updated_at: null,
    audited_at: null,
    diagnostics: {},
    ...neighbours,
  }
}

const NAV_CARD = {
  label: 'Children',
  to: '/registry/children',
  total: 12,
  valid: 11,
  validLabel: 'valid rows',
  done: 3,
  doneLabel: 'audited',
  statuses: [{ key: 'new', label: 'New', count: 5 }],
}

beforeEach(() => setActivePinia(createPinia()))

describe('audit navigation', () => {
  it('sends the child detail back to the children list with the filters', async () => {
    mockRoutes([
      (url) =>
        url.includes('/children/c1') ? jsonResponse(200, entityDetail('c1')) : undefined,
    ])
    const { wrapper } = await mountRouted(ChildDetailView, {
      path: '/registry/children/c1?status=audited&q=kid',
      setup: seedSeason,
    })
    await flushPromises()

    const back = wrapper.findComponent(AuditBackLink)
    expect(back.props('to')).toBe('/registry/children?status=audited&q=kid')
  })

  it('sends a child opened from a family back to that family', async () => {
    mockRoutes([
      (url) =>
        url.includes('/children/c1') ? jsonResponse(200, entityDetail('c1')) : undefined,
    ])
    const { wrapper } = await mountRouted(ChildDetailView, {
      path: '/registry/families/12/children/c1',
      setup: seedSeason,
    })
    await flushPromises()

    const back = wrapper.findComponent(AuditBackLink)
    expect(back.props('to')).toBe('/registry/families/12')
    expect(back.text()).toContain('Family 12')
  })

  it('sends the family and sponsor details back to their lists', async () => {
    mockRoutes([
      (url) =>
        url.includes('/families/1')
          ? jsonResponse(200, { ...entityDetail('1'), entity: 'family' })
          : url.includes('/sponsors/10')
            ? jsonResponse(200, { ...entityDetail('10'), entity: 'sponsor' })
            : undefined,
    ])
    const family = await mountRouted(FamilyDetailView, {
      path: '/registry/families/1?q=doe',
      setup: seedSeason,
    })
    await flushPromises()
    expect(family.wrapper.findComponent(AuditBackLink).props('to')).toBe(
      '/registry/families?q=doe',
    )

    const sponsor = await mountRouted(SponsorDetailView, {
      path: '/registry/sponsors/10',
      setup: seedSeason,
    })
    await flushPromises()
    expect(sponsor.wrapper.findComponent(AuditBackLink).props('to')).toBe(
      '/registry/sponsors',
    )
  })

  it('walks to the neighbouring entry, keeping the filters', async () => {
    mockRoutes([
      (url) =>
        url.includes('/children/c1')
          ? jsonResponse(
              200,
              entityDetail('c1', {
                previous: { key: 'c0', label: 'Previous Kid' },
                next: { key: 'c2', label: 'Next Kid' },
              }),
            )
          : undefined,
    ])
    const { wrapper } = await mountRouted(ChildDetailView, {
      path: '/registry/children/c1?status=audited&q=kid',
      setup: seedSeason,
    })
    await flushPromises()

    const links = wrapper.findAllComponents({ name: 'RouterLinkStub' })
    const next = links.find(
      (link) => link.attributes('data-testid') === 'next-entry',
    )
    expect(next!.props('to')).toBe('/registry/children/c2?status=audited&q=kid')
    expect(next!.text()).toContain('Next Kid')
    const previous = links.find(
      (link) => link.attributes('data-testid') === 'previous-entry',
    )
    expect(previous!.props('to')).toBe(
      '/registry/children/c0?status=audited&q=kid',
    )
  })

  it('sends the audit list back to the audit landing', async () => {
    mockRoutes([
      (url) =>
        url.includes('/sponsors?')
          ? jsonResponse(200, { items: [], total: 0, page: 1, page_size: 50 })
          : undefined,
    ])
    const { wrapper } = await mountRouted(AuditListView, {
      path: '/registry/sponsors',
      props: { segment: 'sponsors' },
      setup: seedSeason,
    })
    await flushPromises()

    expect(wrapper.findComponent(AuditBackLink).props('to')).toBe('/registry')
  })
})

describe('audit nav card totals', () => {
  it('makes the valid rows the big number and keeps the raw total muted', async () => {
    const { wrapper } = await mountRouted(AuditNavCard, {
      path: '/registry',
      props: NAV_CARD,
    })

    expect(wrapper.get('.audit-nav-card-total').text()).toBe('11')
    expect(wrapper.text()).toContain('valid rows')
    expect(wrapper.text()).toContain('12 total rows')
    // The progress bar still measures done against the raw total.
    expect(wrapper.get('.audit-nav-card-progress-text').text()).toContain(
      '3 audited of 12',
    )
  })

  it('names the card with valid, total and progress', async () => {
    const { wrapper } = await mountRouted(AuditNavCard, {
      path: '/registry',
      props: NAV_CARD,
    })

    expect(wrapper.get('.audit-nav-card').attributes('aria-label')).toBe(
      'Children, 11 valid rows, 12 total rows, 3 of 12 audited, 25%',
    )
    expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
  })

  it('shows every duplication row as valid', async () => {
    const { wrapper } = await mountRouted(AuditNavCard, {
      path: '/registry/duplications',
      props: {
        ...NAV_CARD,
        label: 'Duplications',
        to: '/registry/duplications',
        total: 4,
        valid: 4,
        validLabel: 'rows',
        done: 1,
      },
    })

    expect(wrapper.get('.audit-nav-card-total').text()).toBe('4')
    expect(wrapper.text()).toContain('4 total rows')
    expect(wrapper.get('.audit-nav-card').attributes('aria-label')).toBe(
      'Duplications, 4 rows, 4 total rows, 1 of 4 audited, 25%',
    )
  })

  it('measures progress against valid rows and can reach 100%', async () => {
    const { wrapper } = await mountRouted(AuditNavCard, {
      path: '/registry',
      props: {
        ...NAV_CARD,
        total: 100,
        valid: 90,
        ignored: 10,
        done: 90,
      },
    })

    expect(wrapper.get('.audit-nav-card-progress-text').text()).toContain(
      '(100%)',
    )
    expect(wrapper.get('.audit-nav-card-progress-fill').attributes('style')).toContain(
      'width: 100%',
    )
  })

  it('calls duplications groups when told to', async () => {
    const { wrapper } = await mountRouted(AuditNavCard, {
      path: '/registry/duplications',
      props: {
        ...NAV_CARD,
        label: 'Duplications',
        to: '/registry/duplications',
        total: 4,
        valid: 4,
        validLabel: 'valid groups',
        unit: 'groups',
      },
    })

    expect(wrapper.text()).toContain('4 total groups')
    expect(wrapper.get('.audit-nav-card').attributes('aria-label')).toContain(
      '4 total groups',
    )
  })
})
