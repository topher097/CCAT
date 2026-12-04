import { beforeEach, describe, expect, it } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import StatsView from '../src/views/StatsView.vue'
import HomeView from '../src/views/HomeView.vue'
import { useSessionStore } from '../src/stores/session'
import { bodyOf, jsonResponse, mockRoutes, mountRouted } from './helpers'

function withSeason(): void {
  const session = useSessionStore()
  session.season = { id: 1, name: '2026', xmas_date: '2026-12-25' }
  // The run form on this page is coordinator/admin-gated.
  session.me = {
    username: 'runner',
    roles: ['coordinator'],
    csrf_token: 'test',
  }
}

beforeEach(() => setActivePinia(createPinia()))

describe('stats reports', () => {
  it('enqueues a prepared-source stats job', async () => {
    const fetchMock = mockRoutes([
      (url) =>
        url.includes('/seasons/2026/artifacts') ? jsonResponse(200, []) : undefined,
      (url) =>
        url.endsWith('/seasons/2026/jobs')
          ? jsonResponse(202, {
              id: 12,
              job_type: 'stats',
              status: 'queued',
              requester: 'lmboswell',
              attempt: 0,
              cancel_requested: false,
            })
          : undefined,
    ])
    const { wrapper } = await mountRouted(StatsView, {
      path: '/stats',
      setup: withSeason,
    })
    await flushPromises()

    await wrapper.get('input[name="prepared"]').setValue(true)
    await wrapper.get('form').trigger('submit')
    await wrapper.get('[data-testid="confirm"]').trigger('click')
    await flushPromises()

    const call = fetchMock.mock.calls.find(
      (entry) =>
        String(entry[0]).endsWith('/seasons/2026/jobs') &&
        String((entry[1] as RequestInit).method) === 'POST',
    )
    expect(call).toBeDefined()
    expect(bodyOf(call!)).toEqual({
      job_type: 'stats',
      options: { raw: true },
    })
  })

  it('lists HTML/PDF reports with authorized download links', async () => {
    mockRoutes([
      (url) =>
        url.includes('/seasons/2026/artifacts') && url.includes('kind=stats_report')
          ? jsonResponse(200, [
              {
                id: 20,
                kind: 'stats_report',
                filename: 'stats.html',
                meta: { complete: true },
                created_at: '2026-11-19T10:00:00Z',
              },
              {
                id: 21,
                kind: 'stats_report',
                filename: 'stats.pdf',
                meta: { complete: true },
                created_at: '2026-11-19T10:00:00Z',
              },
            ])
          : undefined,
    ])
    const { wrapper } = await mountRouted(StatsView, {
      path: '/stats',
      setup: withSeason,
    })
    await flushPromises()

    const rows = wrapper
      .get('[data-testid="stats-artifacts"]')
      .findAll('tbody tr')
    expect(rows).toHaveLength(2)
    expect(rows[0]!.text()).toContain('HTML')
    expect(rows[1]!.text()).toContain('PDF')
    const hrefs = wrapper
      .findAll('[data-testid="artifact-download"]')
      .map((link) => link.attributes('href'))
    expect(hrefs).toEqual([
      '/api/v1/artifacts/20/download',
      '/api/v1/artifacts/21/download',
    ])
  })

  it('flags an HTML-only report as an incomplete report', async () => {
    mockRoutes([
      (url) =>
        url.includes('/seasons/2026/artifacts')
          ? jsonResponse(200, [
              {
                id: 20,
                kind: 'stats_report',
                filename: 'stats.html',
                meta: { complete: false, mode: 'final' },
                created_at: '2026-11-19T10:00:00Z',
              },
            ])
          : undefined,
    ])
    const { wrapper } = await mountRouted(StatsView, {
      path: '/stats',
      setup: withSeason,
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="stats-incomplete"]').text()).toContain(
      'incomplete report',
    )
  })

  it('renders sponsor and stacked distribution charts on the overview', async () => {
    mockRoutes([
      (url) =>
        url.includes('/stats-data')
          ? jsonResponse(200, {
              available: true,
              reason: null,
              season: '2026',
              generated: '2026-12-02',
              mode: 'final',
              children: 3,
              families: 1,
              sponsors: 1,
              daily: {
                days: ['2026-11-01'],
                series: [{ label: 'Hancock', counts: [2] }],
              },
              sponsor_daily: {
                days: ['2026-11-01', '2026-11-02'],
                series: [{ label: 'Hancock', counts: [1, 1] }],
              },
              genders: [
                {
                  label: 'Males',
                  key: 'male',
                  count: 2,
                  breakdown: { Hancock: 2 },
                },
                {
                  label: 'Females',
                  key: 'female',
                  count: 1,
                  breakdown: { Calumet: 1 },
                },
              ],
              ages: [
                { age: 4, count: 3, breakdown: { male: 2, female: 1 } },
              ],
              table: [],
            })
          : undefined,
      (url) =>
        url.includes('/overview')
          ? jsonResponse(200, {
              season: '2026',
              entities: {},
              diagnostics: {},
              artifacts: {},
              last_jobs: {},
              data_revision: null,
            })
          : undefined,
    ])
    const { wrapper } = await mountRouted(HomeView, {
      path: '/',
      setup: withSeason,
    })
    await flushPromises()

    expect(
      wrapper.find('[data-testid="stats-sponsor-daily"]').exists(),
    ).toBe(true)
    expect(wrapper.findAll('[data-testid="stats-sponsor-segment"]')).toHaveLength(
      2,
    )
    expect(
      wrapper
        .findAll('[data-testid="stats-gender-bar"]')
        .map((bar) => bar.attributes('data-series')),
    ).toEqual(['Hancock', 'Calumet'])
    expect(
      wrapper
        .findAll('[data-testid="stats-age-bar"]')
        .map((bar) => bar.attributes('data-series')),
    ).toEqual(['male', 'female'])
  })
})
