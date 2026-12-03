<script setup lang="ts">
/** Live stats-report panel: daily admissions, distributions, location table. */

import {
  computed,
  onMounted,
  onUnmounted,
  ref,
  watch,
} from 'vue'

import {
  fetchStatsData,
  type StatsPopulation,
} from '../api/statsData'
import type { StatsData, StatsTableRow } from '../api/statsData'

const props = defineProps<{ season: string }>()

const POLL_MS = 30_000
const COLORS = [
  '#12324f',
  '#2f6f8f',
  '#d9822b',
  '#6a8f3f',
  '#9e2b25',
  '#7a5aa6',
  '#b08968',
  '#3f7f6f',
]

const report = ref<StatsData | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
const hiddenSeries = ref<string[]>([])
const hoverDay = ref<number | null>(null)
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

function toggleSeries(label: string): void {
  hiddenSeries.value = hiddenSeries.value.includes(label)
    ? hiddenSeries.value.filter((item) => item !== label)
    : [...hiddenSeries.value, label]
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
const visibleSeries = computed(() =>
  daily.value.series.filter(
    (series) => !hiddenSeries.value.includes(series.label),
  ),
)

function colorFor(label: string): string {
  const index = daily.value.series.findIndex(
    (series) => series.label === label,
  )
  return COLORS[index % COLORS.length] ?? COLORS[0]!
}

const DAY_SLOT = 40
const DAILY_H = 180
const DAILY_TOP = 12
const DAILY_AXIS = 26

const dailyMax = computed(() => {
  const series = visibleSeries.value
  return Math.max(
    1,
    ...daily.value.days.map((_, index) =>
      series.reduce((sum, item) => sum + (item.counts[index] ?? 0), 0),
    ),
  )
})

const dailyWidth = computed(() =>
  Math.max(320, daily.value.days.length * DAY_SLOT + 16),
)

type DailySegment = {
  key: string
  label: string
  x: number
  y: number
  width: number
  height: number
  color: string
}

const dailySegments = computed<DailySegment[]>(() => {
  const segments: DailySegment[] = []
  const plotHeight = DAILY_H - DAILY_AXIS - DAILY_TOP
  const barWidth = DAY_SLOT - 10
  daily.value.days.forEach((day, index) => {
    let bottom = DAILY_H - DAILY_AXIS
    for (const series of visibleSeries.value) {
      const count = series.counts[index] ?? 0
      if (count <= 0) continue
      const height = (count / dailyMax.value) * plotHeight
      bottom -= height
      segments.push({
        key: `${day}:${series.label}`,
        label: series.label,
        x: 8 + index * DAY_SLOT + 5,
        y: bottom,
        width: barWidth,
        height,
        color: colorFor(series.label),
      })
    }
  })
  return segments
})

function dayX(index: number): number {
  return 8 + index * DAY_SLOT
}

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

const genderBars = computed(() => {
  const max = Math.max(1, ...genders.value.map((item) => item.count))
  return genders.value.map((item, index) => ({
    ...item,
    ...barLayout(item.count, index, genders.value.length, max),
  }))
})

const ageBars = computed(() => {
  const max = Math.max(1, ...ages.value.map((item) => item.count))
  return ages.value.map((item, index) => ({
    ...item,
    ...barLayout(item.count, index, ages.value.length, max),
  }))
})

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
        <h3 style="margin-top: 0">Daily admissions</h3>
        <div class="status-line" data-testid="stats-legend">
          <button
            v-for="series in daily.series"
            :key="series.label"
            type="button"
            class="chip"
            :class="{ 'legend-off': hiddenSeries.includes(series.label) }"
            :aria-pressed="!hiddenSeries.includes(series.label)"
            :data-testid="series.label"
            @click="toggleSeries(series.label)"
          >
            <span
              class="swatch"
              :style="{ background: colorFor(series.label) }"
            />
            {{ series.label }}
          </button>
        </div>

        <div class="chart-wrap" data-testid="stats-daily">
          <svg
            :viewBox="`0 0 ${dailyWidth} ${DAILY_H}`"
            role="img"
            aria-label="Daily admissions by pickup location"
            style="width: 100%; height: auto"
          >
            <rect
              v-for="segment in dailySegments"
              :key="segment.key"
              :x="segment.x"
              :y="segment.y"
              :width="segment.width"
              :height="segment.height"
              :fill="segment.color"
              data-testid="stats-daily-segment"
              :data-series="segment.label"
            />
            <text
              v-for="(day, index) in daily.days"
              :key="`tick-${day}`"
              :x="dayX(index) + DAY_SLOT / 2"
              :y="DAILY_H - 8"
              text-anchor="middle"
              font-size="9"
              fill="#5c6b7a"
            >
              {{ day.slice(5) }}
            </text>
            <rect
              v-for="(day, index) in daily.days"
              :key="`hit-${day}`"
              :x="dayX(index)"
              :y="DAILY_TOP"
              :width="DAY_SLOT"
              :height="DAILY_H - DAILY_AXIS - DAILY_TOP"
              fill="transparent"
              data-testid="stats-day"
              :data-day="day"
              @mouseenter="hoverDay = index"
              @mouseleave="hoverDay = null"
            />
          </svg>
          <div
            v-if="hoverDay !== null"
            class="chart-tooltip"
            data-testid="stats-tooltip"
          >
            <strong>{{ daily.days[hoverDay] }}</strong>
            <div v-for="series in visibleSeries" :key="series.label">
              {{ series.label }}: {{ series.counts[hoverDay] ?? 0 }}
            </div>
          </div>
        </div>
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
            <svg
              :viewBox="`0 0 ${DIST_W} ${DIST_H}`"
              role="img"
              aria-label="Children by gender"
              data-testid="stats-genders"
              style="width: 100%; height: auto"
            >
              <rect
                v-for="bar in genderBars"
                :key="bar.label"
                :x="bar.x"
                :y="bar.y"
                :width="bar.width"
                :height="bar.height"
                fill="#2f6f8f"
                data-testid="stats-gender-bar"
                @mouseenter="distTip = `${bar.label}: ${bar.count}`"
                @mouseleave="distTip = null"
              />
              <text
                v-for="bar in genderBars"
                :key="`label-${bar.label}`"
                :x="bar.x + bar.width / 2"
                :y="DIST_H - 8"
                text-anchor="middle"
                font-size="10"
                fill="#5c6b7a"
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
              aria-label="Children by age"
              data-testid="stats-ages"
              style="width: 100%; height: auto"
            >
              <rect
                v-for="bar in ageBars"
                :key="bar.age"
                :x="bar.x"
                :y="bar.y"
                :width="bar.width"
                :height="bar.height"
                fill="#d9822b"
                data-testid="stats-age-bar"
                @mouseenter="distTip = `age ${bar.age}: ${bar.count}`"
                @mouseleave="distTip = null"
              />
              <text
                v-for="bar in ageBars"
                :key="`label-${bar.age}`"
                :x="bar.x + bar.width / 2"
                :y="DIST_H - 8"
                text-anchor="middle"
                font-size="10"
                fill="#5c6b7a"
              >
                {{ bar.age }}
              </text>
            </svg>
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
  background: #fff;
  border: 1px solid #d7dee6;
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
