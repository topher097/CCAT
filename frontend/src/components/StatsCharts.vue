<script setup lang="ts">
/** Live stats-report panel: daily admissions, distributions, location table. */

import {
  computed,
  onMounted,
  onUnmounted,
  ref,
  watch,
} from 'vue'

import DailyBarsChart from './DailyBarsChart.vue'
import {
  fetchStatsData,
  type StatsPopulation,
} from '../api/statsData'
import type { StatsData, StatsTableRow } from '../api/statsData'

const props = defineProps<{ season: string }>()

const POLL_MS = 30_000
// Data palette, shared by both charts and both themes. The first slot was
// #12324f, which is invisible on the dark surface (#1a222b, 1.2:1), so it is
// the lighter blue that reads on both surfaces (4.2:1 dark, 3.8:1 light).
const COLORS = [
  '#4a86c8',
  '#2f6f8f',
  '#d9822b',
  '#6a8f3f',
  '#9e2b25',
  '#7a5aa6',
  '#b08968',
  '#3f7f6f',
]

// Distinct testid sets so two daily charts keep independent DOM hooks.
const DAILY_IDS = {
  chart: 'stats-daily',
  segment: 'stats-daily-segment',
  day: 'stats-day',
  legend: 'stats-legend',
  tooltip: 'stats-tooltip',
}
const SPONSOR_IDS = {
  chart: 'stats-sponsor-daily',
  segment: 'stats-sponsor-segment',
  day: 'stats-sponsor-day',
  legend: 'stats-sponsor-legend',
  tooltip: 'stats-sponsor-tooltip',
}

const report = ref<StatsData | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
const hiddenGenderSeries = ref<string[]>([])
const distTip = ref<string | null>(null)
// Which rows the statistics count: valid (non-ignored, default),
// audit (audited only), or all rows.
const population = ref<StatsPopulation>('valid')
let timer: ReturnType<typeof setInterval> | null = null

async function refresh(): Promise<void> {
  if (!props.season) return
  loading.value = true
  error.value = null
  try {
    report.value = await fetchStatsData(props.season, population.value)
  } catch (failure) {
    error.value =
      failure instanceof Error ? failure.message : 'stats data unavailable'
  } finally {
    loading.value = false
  }
}

function toggleGenderSeries(key: string): void {
  hiddenGenderSeries.value = hiddenGenderSeries.value.includes(key)
    ? hiddenGenderSeries.value.filter((item) => item !== key)
    : [...hiddenGenderSeries.value, key]
}

const unavailableReason = computed(() => {
  if (!report.value) return null
  if (!report.value.available) {
    return report.value.reason ?? 'stats data unavailable'
  }
  return report.value.daily.days.length === 0 ? 'no data' : null
})

const daily = computed(
  () => report.value?.daily ?? { days: [], series: [] },
)
const sponsorDaily = computed(
  () => report.value?.sponsor_daily ?? { days: [], series: [] },
)

const DIST_W = 300
const DIST_H = 160
const DIST_TOP = 10
const DIST_AXIS = 22

function barLayout(
  count: number,
  index: number,
  total: number,
  max: number,
): { x: number; y: number; width: number; height: number } {
  const gap = 8
  const slot = (DIST_W - 2 * gap) / Math.max(1, total)
  const width = Math.max(6, slot - gap)
  const height = (count / max) * (DIST_H - DIST_TOP - DIST_AXIS)
  return {
    x: gap + index * slot + (slot - width) / 2,
    y: DIST_H - DIST_AXIS - height,
    width,
    height,
  }
}

const genders = computed(() => report.value?.genders ?? [])
const ages = computed(() => report.value?.ages ?? [])

/** Location order across gender breakdowns; drives stable segment colors. */
const genderBreakdownKeys = computed(() => {
  const keys: string[] = []
  for (const item of genders.value) {
    for (const key of Object.keys(item.breakdown ?? {})) {
      if (!keys.includes(key)) keys.push(key)
    }
  }
  return keys
})

function genderColorFor(key: string): string {
  const index = genderBreakdownKeys.value.indexOf(key)
  return COLORS[index % COLORS.length] ?? COLORS[0]!
}

// Age breakdowns use the location-independent gender palette.
const AGE_COLORS: Record<string, string> = {
  male: '#2f6f8f',
  female: '#d9822b',
  'non-binary': '#7a5aa6',
  unspecified: '#b08968',
}

/** Age-legend entries in palette order. */
const AGE_LEGEND = [
  { key: 'male', label: 'Male' },
  { key: 'female', label: 'Female' },
  { key: 'non-binary', label: 'Non-binary' },
  { key: 'unspecified', label: 'Unspecified' },
] as const

/** The age legend only makes sense once the bars actually stack. */
const ageStacked = computed(() =>
  ages.value.some((item) => Object.keys(item.breakdown ?? {}).length > 0),
)

type DistEntry = { key: string; count: number; color: string }
type DistBarItem = {
  key: string
  label: string
  count: number
  stacked: boolean
  entries: DistEntry[]
}
type DistBar = {
  key: string
  label: string
  x: number
  y: number
  width: number
  height: number
  segments: (DistEntry & {
    barLabel: string
    barCount: number
    stacked: boolean
    x: number
    y: number
    width: number
    height: number
  })[]
}

/** One bar per item: stack its entries, or fall back to a single block. */
function stackedBars(items: DistBarItem[], hidden: string[]): DistBar[] {
  const visible = items.map((item) => {
    const entries = item.entries.filter(
      (entry) => !hidden.includes(entry.key),
    )
    const total = entries.reduce((sum, entry) => sum + entry.count, 0)
    return { item, entries, total }
  })
  const max = Math.max(1, ...visible.map((entry) => entry.total))
  return visible.map(({ item, entries, total }, index) => {
    const layout = barLayout(total, index, visible.length, max)
    let bottom = layout.y + layout.height
    const segments: DistBar['segments'] = []
    for (const entry of entries) {
      if (entry.count <= 0) continue
      const height = (entry.count / total) * layout.height
      bottom -= height
      segments.push({
        ...entry,
        barLabel: item.label,
        barCount: item.count,
        stacked: item.stacked,
        x: layout.x,
        y: bottom,
        width: layout.width,
        height,
      })
    }
    return { key: item.key, label: item.label, ...layout, segments }
  })
}

const genderBars = computed(() =>
  stackedBars(
    genders.value.map((item) => {
      const keys = Object.keys(item.breakdown ?? {})
      return {
        key: item.label,
        label: item.label,
        count: item.count,
        stacked: keys.length > 0,
        entries:
          keys.length > 0
            ? keys.map((key) => ({
                key,
                count: item.breakdown?.[key] ?? 0,
                color: genderColorFor(key),
              }))
            : [{ key: item.key, count: item.count, color: '#2f6f8f' }],
      }
    }),
    hiddenGenderSeries.value,
  ),
)

const ageBars = computed(() =>
  stackedBars(
    ages.value.map((item) => {
      const keys = Object.keys(item.breakdown ?? {})
      return {
        key: String(item.age),
        label: String(item.age),
        count: item.count,
        stacked: keys.length > 0,
        entries:
          keys.length > 0
            ? keys.map((key) => ({
                key,
                count: item.breakdown?.[key] ?? 0,
                color: AGE_COLORS[key] ?? '#3f7f6f',
              }))
            : [{ key: 'all', count: item.count, color: '#d9822b' }],
      }
    }),
    [],
  ),
)

const genderSegments = computed(() =>
  genderBars.value.flatMap((bar) => bar.segments),
)
const ageSegments = computed(() =>
  ageBars.value.flatMap((bar) => bar.segments),
)

const tableRows = computed(() => report.value?.table ?? [])
// Table columns are {label, key?}: headers show display labels; the
// key is the lowercase name in table[].genders.  "Children" (the
// valid total per site) sits right after "Females".
const tableColumns = computed(() => {
  const columns: { label: string; key?: string }[] = []
  let placed = false
  for (const item of report.value?.genders ?? []) {
    columns.push({ label: item.label, key: item.key })
    if (item.label === 'Females') {
      columns.push({ label: 'Children' })
      placed = true
    }
  }
  if (!placed) columns.push({ label: 'Children' })
  return columns
})

function isTotal(row: StatsTableRow): boolean {
  return row.label === 'All locations'
}

onMounted(async () => {
  await refresh()
  timer = setInterval(() => {
    if (!document.hidden) void refresh()
  }, POLL_MS)
})

watch(population, () => {
  void refresh()
})

onUnmounted(() => {
  if (timer !== null) clearInterval(timer)
  timer = null
})
</script>

<template>
  <section data-testid="stats-charts">
    <div class="status-line" style="justify-content: space-between">
      <h2 style="margin: 0">Season statistics</h2>
      <span class="status-line">
        <label for="stats-population" class="muted">Rows</label>
        <select
          id="stats-population"
          v-model="population"
          data-testid="stats-population"
        >
          <option value="valid">valid</option>
          <option value="audit">audit</option>
          <option value="all">all</option>
        </select>
        <button type="button" :disabled="loading" @click="refresh">
          Refresh
        </button>
      </span>
    </div>

    <p v-if="loading && !report" data-testid="stats-loading">
      Loading statistics…
    </p>
    <p
      v-else-if="error"
      class="error-text"
      role="alert"
      data-testid="stats-error"
    >
      Statistics failed: {{ error }}.
      <button type="button" @click="refresh">Retry</button>
    </p>
    <p
      v-else-if="unavailableReason"
      class="muted"
      data-testid="stats-data-unavailable"
    >
      {{ unavailableReason }}
    </p>

    <template v-else-if="report">
      <p class="muted" data-testid="stats-header">
        children {{ report.children }} · families {{ report.families }} ·
        sponsors with angels {{ report.sponsors }}
        <span class="muted">
          · {{ report.mode }} · generated {{ report.generated }}
        </span>
      </p>

      <section class="card" style="margin-top: 1rem">
        <h3 style="margin-top: 0">Daily Angel Admissions</h3>
        <DailyBarsChart
          :data="daily"
          :ids="DAILY_IDS"
          label="Daily Angel admissions by pickup location"
        />
      </section>

      <section
        v-if="sponsorDaily.days.length > 0"
        class="card"
        style="margin-top: 1rem"
        data-testid="stats-sponsor-card"
      >
        <h3 style="margin-top: 0">Daily Sponsor Admissions</h3>
        <DailyBarsChart
          :data="sponsorDaily"
          :ids="SPONSOR_IDS"
          label="Daily sponsor admissions by dropoff location"
        />
      </section>

      <section
        class="card"
        style="margin-top: 1rem"
        data-testid="stats-distribution"
      >
        <h3 style="margin-top: 0">Distribution</h3>
        <div class="chart-wrap dist-grid">
          <figure>
            <figcaption>Gender</figcaption>
            <div
              v-if="genderBreakdownKeys.length > 0"
              class="status-line"
              data-testid="stats-gender-legend"
            >
              <button
                v-for="key in genderBreakdownKeys"
                :key="key"
                type="button"
                class="chip"
                :class="{ 'legend-off': hiddenGenderSeries.includes(key) }"
                :aria-pressed="!hiddenGenderSeries.includes(key)"
                :data-testid="`gender-${key}`"
                @click="toggleGenderSeries(key)"
              >
                <span
                  class="swatch"
                  :style="{ background: genderColorFor(key) }"
                />
                {{ key }}
              </button>
            </div>
            <svg
              :viewBox="`0 0 ${DIST_W} ${DIST_H}`"
              role="img"
              aria-label="Children by gender, stacked by pickup location"
              data-testid="stats-genders"
              style="width: 100%; height: auto"
            >
              <rect
                v-for="segment in genderSegments"
                :key="`${segment.barLabel}:${segment.key}`"
                :x="segment.x"
                :y="segment.y"
                :width="segment.width"
                :height="segment.height"
                :fill="segment.color"
                data-testid="stats-gender-bar"
                :data-series="segment.key"
                @mouseenter="
                  distTip = segment.stacked
                    ? `${segment.barLabel} · ${segment.key}: ${segment.count}`
                    : `${segment.barLabel}: ${segment.barCount}`
                "
                @mouseleave="distTip = null"
              />
              <text
                v-for="bar in genderBars"
                :key="`label-${bar.key}`"
                :x="bar.x + bar.width / 2"
                :y="DIST_H - 8"
                text-anchor="middle"
                font-size="10"
                :style="{ fill: 'var(--muted, #5c6b7a)' }"
              >
                {{ bar.label }}
              </text>
            </svg>
          </figure>
          <figure>
            <figcaption>Age</figcaption>
            <svg
              :viewBox="`0 0 ${DIST_W} ${DIST_H}`"
              role="img"
              aria-label="Children by age, stacked by gender"
              data-testid="stats-ages"
              style="width: 100%; height: auto"
            >
              <rect
                v-for="segment in ageSegments"
                :key="`${segment.barLabel}:${segment.key}`"
                :x="segment.x"
                :y="segment.y"
                :width="segment.width"
                :height="segment.height"
                :fill="segment.color"
                data-testid="stats-age-bar"
                :data-series="segment.key"
                @mouseenter="
                  distTip = segment.stacked
                    ? `age ${segment.barLabel} · ${segment.key}: ${segment.count}`
                    : `age ${segment.barLabel}: ${segment.barCount}`
                "
                @mouseleave="distTip = null"
              />
              <text
                v-for="bar in ageBars"
                :key="`label-${bar.key}`"
                :x="bar.x + bar.width / 2"
                :y="DIST_H - 8"
                text-anchor="middle"
                font-size="10"
                :style="{ fill: 'var(--muted, #5c6b7a)' }"
              >
                {{ bar.label }}
              </text>
            </svg>
            <div
              v-if="ageStacked"
              class="status-line"
              data-testid="stats-age-legend"
            >
              <span
                v-for="entry in AGE_LEGEND"
                :key="entry.key"
                class="chip"
                :data-testid="`age-${entry.key}`"
              >
                <span
                  class="swatch"
                  :style="{ background: AGE_COLORS[entry.key] }"
                />
                {{ entry.label }}
              </span>
            </div>
          </figure>
          <div
            v-if="distTip"
            class="chart-tooltip dist-tooltip"
            data-testid="stats-tooltip"
          >
            {{ distTip }}
          </div>
        </div>
      </section>

      <section class="card" style="margin-top: 1rem">
        <h3 style="margin-top: 0">By location</h3>
        <table class="data" data-testid="stats-table">
          <thead>
            <tr>
              <th>Location</th>
              <th v-for="column in tableColumns" :key="column.label">
                {{ column.label }}
              </th>
              <th>Families</th>
              <th>Sponsors</th>
              <th>Sponsored</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in tableRows"
              :key="row.label"
              :class="{ 'total-row': isTotal(row) }"
            >
              <td>{{ row.label }}</td>
              <td v-for="column in tableColumns" :key="column.label">
                {{
                  column.key === undefined
                    ? row.children
                    : (row.genders[column.key] ?? 0)
                }}
              </td>
              <td>{{ row.families }}</td>
              <td>{{ row.sponsors }}</td>
              <td>{{ row.sponsored }}</td>
            </tr>
          </tbody>
        </table>
      </section>
    </template>
  </section>
</template>

<style scoped>
.chart-wrap {
  position: relative;
}

.chart-tooltip {
  position: absolute;
  top: 0.25rem;
  left: 0.25rem;
  background: var(--surface, #fff);
  border: 1px solid var(--border, #d7dee6);
  border-radius: 4px;
  padding: 0.35rem 0.5rem;
  font-size: 0.8rem;
  pointer-events: none;
}

.dist-tooltip {
  left: auto;
  right: 0.25rem;
}

.swatch {
  display: inline-block;
  width: 0.7rem;
  height: 0.7rem;
  border-radius: 2px;
  margin-right: 0.3rem;
  vertical-align: middle;
}

.chip.legend-off {
  opacity: 0.45;
  text-decoration: line-through;
}

.dist-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 1rem;
}

.dist-grid figure {
  margin: 0;
}

.dist-grid figcaption {
  font-size: 0.85rem;
  font-weight: 600;
}

tr.total-row {
  font-weight: 600;
}
</style>
