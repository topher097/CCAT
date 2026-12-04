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

    expect(wrapper.text()).toContain('Daily Angel Admissions')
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
    // Without breakdowns both distribution charts fall back to one block.
    expect(
      wrapper
        .findAll('[data-testid="stats-gender-bar"]')
        .map((bar) => bar.attributes('data-series')),
    ).toEqual(['male', 'female'])
    expect(
      wrapper
        .findAll('[data-testid="stats-age-bar"]')
        .map((bar) => bar.attributes('data-series')),
    ).toEqual(['all', 'all'])
  })

  it('renders a separate sponsor daily chart with independent toggles', async () => {
    mockRoutes([
      () =>
        jsonResponse(200, {
          ...SAMPLE,
          sponsor_daily: {
            days: ['2026-11-01', '2026-11-02'],
            series: [
              { label: 'Hancock', counts: [1, 0] },
              { label: 'Calumet', counts: [0, 2] },
            ],
          },
        }),
    ])
    const wrapper = mountCharts()
    await flushPromises()

    expect(wrapper.text()).toContain('Daily Sponsor Admissions')
    expect(
      wrapper.find('[data-testid="stats-sponsor-daily"] svg').exists(),
    ).toBe(true)
    const segments = wrapper.findAll('[data-testid="stats-sponsor-segment"]')
    expect(segments).toHaveLength(2)
    expect(segments.map((bar) => bar.attributes('data-series'))).toEqual([
      'Hancock',
      'Calumet',
    ])

    await wrapper
      .get('[data-testid="stats-sponsor-day"][data-day="2026-11-02"]')
      .trigger('mouseenter')
    expect(
      wrapper.get('[data-testid="stats-sponsor-tooltip"]').text(),
    ).toContain('Calumet: 2')

    // Toggling the sponsor legend leaves the angel chart untouched.
    await wrapper.get('[data-testid="Calumet"]').trigger('click')
    expect(wrapper.findAll('[data-testid="stats-sponsor-segment"]')).toHaveLength(
      1,
    )
    expect(wrapper.findAll('[data-testid="stats-daily-segment"]')).toHaveLength(
      3,
    )
  })

  it('hides the sponsor chart when sponsor_daily is absent', async () => {
    mockRoutes([() => jsonResponse(200, SAMPLE)])
    const wrapper = mountCharts()
    await flushPromises()

    expect(wrapper.find('[data-testid="stats-sponsor-card"]').exists()).toBe(
      false,
    )
    expect(
      wrapper.find('[data-testid="stats-sponsor-daily"]').exists(),
    ).toBe(false)
  })

  it('stacks gender bars by location with toggleable legend chips', async () => {
    mockRoutes([
      () =>
        jsonResponse(200, {
          ...SAMPLE,
          genders: [
            {
              label: 'Males',
              key: 'male',
              count: 3,
              breakdown: { Hancock: 2, Calumet: 1 },
            },
            {
              label: 'Females',
              key: 'female',
              count: 2,
              breakdown: { Hancock: 2 },
            },
          ],
        }),
    ])
    const wrapper = mountCharts()
    await flushPromises()

    const segments = wrapper.findAll('[data-testid="stats-gender-bar"]')
    expect(segments).toHaveLength(3)
    expect(segments.map((bar) => bar.attributes('data-series'))).toEqual([
      'Hancock',
      'Calumet',
      'Hancock',
    ])
    // First palette slot is the light/dark-safe blue (was #12324f, invisible on
    // the dark surface).
    expect(segments[0]!.attributes('fill')).toBe('#4a86c8')
    expect(segments[1]!.attributes('fill')).toBe('#2f6f8f')

    await wrapper.get('[data-testid="gender-Hancock"]').trigger('click')
    const remaining = wrapper.findAll('[data-testid="stats-gender-bar"]')
    expect(remaining.map((bar) => bar.attributes('data-series'))).toEqual([
      'Calumet',
    ])
  })

  it('stacks age bars by gender with fixed segment colors', async () => {
    mockRoutes([
      () =>
        jsonResponse(200, {
          ...SAMPLE,
          ages: [
            { age: 4, count: 3, breakdown: { male: 2, female: 1 } },
            { age: 5, count: 2, breakdown: { unspecified: 2 } },
          ],
        }),
    ])
    const wrapper = mountCharts()
    await flushPromises()

    const segments = wrapper.findAll('[data-testid="stats-age-bar"]')
    expect(segments).toHaveLength(3)
    expect(segments.map((bar) => bar.attributes('data-series'))).toEqual([
      'male',
      'female',
      'unspecified',
    ])
    expect(segments[0]!.attributes('fill')).toBe('#2f6f8f')
    expect(segments[1]!.attributes('fill')).toBe('#d9822b')
    expect(segments[2]!.attributes('fill')).toBe('#b08968')

    const legend = wrapper.get('[data-testid="stats-age-legend"]')
    const entries = legend.findAll('[data-testid^="age-"]')
    expect(entries.map((chip) => chip.text())).toEqual([
      'Male',
      'Female',
      'Non-binary',
      'Unspecified',
    ])
    expect(entries[0]!.get('.swatch').attributes('style')).toContain(
      'rgb(47, 111, 143)',
    )
  })

  it('hides the age legend while the bars do not stack', async () => {
    mockRoutes([() => jsonResponse(200, SAMPLE)])
    const wrapper = mountCharts()
    await flushPromises()

    expect(wrapper.find('[data-testid="stats-age-legend"]').exists()).toBe(
      false,
    )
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
