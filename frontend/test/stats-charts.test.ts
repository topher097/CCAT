import { describe, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import StatsCharts from '../src/components/StatsCharts.vue'
import type { StatsData } from '../src/api/statsData'
import { jsonResponse, mockRoutes } from './helpers'

const SAMPLE: StatsData = {
  available: true,
  reason: null,
  season: '2026',
  generated: '2026-12-02',
  mode: 'final',
  children: 3,
  families: 2,
  sponsors: 2,
  daily: {
    days: ['2026-11-01', '2026-11-02'],
    series: [
      { label: 'Site A', counts: [1, 2] },
      { label: 'Site B', counts: [2, 0] },
    ],
  },
  genders: [
    { label: 'Males', key: 'male', count: 1 },
    { label: 'Females', key: 'female', count: 2 },
  ],
  ages: [
    { age: 4, count: 2 },
    { age: 5, count: 1 },
  ],
  table: [
    {
      label: 'Site A',
      genders: { male: 0, female: 2 },
      children: 2,
      families: 1,
      sponsors: 1,
      sponsored: 1,
    },
    {
      label: 'Site B',
      genders: { male: 1, female: 0 },
      children: 1,
      families: 1,
      sponsors: 1,
      sponsored: 1,
    },
    {
      label: 'All locations',
      genders: { male: 1, female: 2 },
      children: 3,
      families: 2,
      sponsors: 2,
      sponsored: 2,
    },
  ],
}

function mountCharts() {
  return mount(StatsCharts, { props: { season: '2026' } })
}

describe('stats charts panel', () => {
  it('renders daily stacked bars from the payload', async () => {
    mockRoutes([() => jsonResponse(200, SAMPLE)])
    const wrapper = mountCharts()
    await flushPromises()

    expect(wrapper.find('[data-testid="stats-daily"] svg').exists()).toBe(true)
    // Day 1: Site A 1 + Site B 2; day 2: Site A 2 only.
    expect(
      wrapper.findAll('[data-testid="stats-daily-segment"]'),
    ).toHaveLength(3)
    expect(
      wrapper.find('[data-testid="stats-genders"]').exists(),
    ).toBe(true)
    expect(
      wrapper.findAll('[data-testid="stats-genders"] rect'),
    ).toHaveLength(2)
    expect(wrapper.findAll('[data-testid="stats-ages"] rect')).toHaveLength(2)
  })

  it('toggles a location off its segments and tooltip', async () => {
    mockRoutes([() => jsonResponse(200, SAMPLE)])
    const wrapper = mountCharts()
    await flushPromises()

    await wrapper.get('[data-day="2026-11-01"]').trigger('mouseenter')
    const tooltip = wrapper.get('[data-testid="stats-tooltip"]')
    expect(tooltip.text()).toContain('Site A: 1')
    expect(tooltip.text()).toContain('Site B: 2')

    await wrapper.get('[data-testid="Site A"]').trigger('click')

    const segments = wrapper.findAll('[data-testid="stats-daily-segment"]')
    expect(segments).toHaveLength(1)
    expect(segments[0]!.attributes('data-series')).toBe('Site B')
    expect(wrapper.get('[data-testid="stats-tooltip"]').text()).not.toContain(
      'Site A',
    )
    expect(wrapper.get('[data-testid="stats-tooltip"]').text()).toContain(
      'Site B: 2',
    )
  })

  it('shows the date and per-location counts on hover', async () => {
    mockRoutes([() => jsonResponse(200, SAMPLE)])
    const wrapper = mountCharts()
    await flushPromises()

    expect(wrapper.find('[data-testid="stats-tooltip"]').exists()).toBe(false)
    await wrapper.get('[data-day="2026-11-02"]').trigger('mouseenter')

    const tooltip = wrapper.get('[data-testid="stats-tooltip"]')
    expect(tooltip.text()).toContain('2026-11-02')
    expect(tooltip.text()).toContain('Site A: 2')
    expect(tooltip.text()).toContain('Site B: 0')

    await wrapper.get('[data-day="2026-11-02"]').trigger('mouseleave')
    expect(wrapper.find('[data-testid="stats-tooltip"]').exists()).toBe(false)
  })

  it('places the Children column right after Females', async () => {
    mockRoutes([() => jsonResponse(200, SAMPLE)])
    const wrapper = mountCharts()
    await flushPromises()

    const headers = wrapper
      .findAll('[data-testid="stats-table"] th')
      .map((cell) => cell.text())
    expect(headers).toEqual([
      'Location',
      'Males',
      'Females',
      'Children',
      'Families',
      'Sponsors',
      'Sponsored',
    ])
    const cells = wrapper
      .findAll('[data-testid="stats-table"] tbody tr')
      .slice(0, 1)
      .flatMap((row) => row.findAll('td').map((cell) => cell.text()))
    expect(cells).toEqual(['Site A', '0', '2', '2', '1', '1', '1'])
  })

  it('refetches with the selected population', async () => {
    const urls: string[] = []
    mockRoutes([
      (url) => {
        urls.push(url)
        return jsonResponse(200, SAMPLE)
      },
    ])
    const wrapper = mountCharts()
    await flushPromises()
    expect(urls[0]).toContain('population=valid')

    await wrapper.get('[data-testid="stats-population"]').setValue('audit')
    await flushPromises()
    expect(urls).toHaveLength(2)
    expect(urls[1]).toContain('population=audit')
  })

  it('renders the unavailable state with the server reason', async () => {
    mockRoutes([
      () =>
        jsonResponse(200, {
          ...SAMPLE,
          available: false,
          reason: 'report not generated',
        }),
    ])
    const wrapper = mountCharts()
    await flushPromises()

    expect(
      wrapper.get('[data-testid="stats-data-unavailable"]').text(),
    ).toContain('report not generated')
  })

  it('treats an empty daily series as no data', async () => {
    mockRoutes([
      () =>
        jsonResponse(200, {
          ...SAMPLE,
          daily: { days: [], series: [] },
        }),
    ])
    const wrapper = mountCharts()
    await flushPromises()

    expect(
      wrapper.get('[data-testid="stats-data-unavailable"]').text(),
    ).toContain('no data')
  })

  it('renders the error state with a retry button', async () => {
    mockRoutes([
      () =>
        jsonResponse(500, {
          detail: { code: 'internal_error', message: 'stats exploded' },
        }),
    ])
    const wrapper = mountCharts()
    await flushPromises()

    const error = wrapper.get('[data-testid="stats-error"]')
    expect(error.text()).toContain('stats exploded')
    expect(error.text()).toContain('Retry')
  })
})
