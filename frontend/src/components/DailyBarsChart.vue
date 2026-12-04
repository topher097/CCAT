<script setup lang="ts">
/** Stacked per-day bars with a toggleable series legend (one daily chart). */

import { computed, ref } from 'vue'

import type { StatsDaily } from '../api/statsData'

const props = defineProps<{
  data: StatsDaily
  label: string
  /** Base data-testids so two instances keep distinct hooks. */
  ids: {
    chart: string
    segment: string
    day: string
    legend: string
    tooltip: string
  }
}>()

// Data palette, unthemed on purpose. The first slot was #12324f, which is
// invisible on the dark surface (#1a222b, 1.2:1), so it is now a lighter blue
// that reads on both surfaces (4.2:1 dark, 3.8:1 light).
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

const hiddenSeries = ref<string[]>([])
const hoverDay = ref<number | null>(null)

function toggleSeries(label: string): void {
  hiddenSeries.value = hiddenSeries.value.includes(label)
    ? hiddenSeries.value.filter((item) => item !== label)
    : [...hiddenSeries.value, label]
}

const visibleSeries = computed(() =>
  props.data.series.filter(
    (series) => !hiddenSeries.value.includes(series.label),
  ),
)

function colorFor(label: string): string {
  const index = props.data.series.findIndex(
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
    ...props.data.days.map((_, index) =>
      series.reduce((sum, item) => sum + (item.counts[index] ?? 0), 0),
    ),
  )
})

const dailyWidth = computed(() =>
  Math.max(320, props.data.days.length * DAY_SLOT + 16),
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
  props.data.days.forEach((day, index) => {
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
</script>

<template>
  <div class="status-line" :data-testid="ids.legend">
    <button
      v-for="series in data.series"
      :key="series.label"
      type="button"
      class="chip"
      :class="{ 'legend-off': hiddenSeries.includes(series.label) }"
      :aria-pressed="!hiddenSeries.includes(series.label)"
      :data-testid="series.label"
      @click="toggleSeries(series.label)"
    >
      <span class="swatch" :style="{ background: colorFor(series.label) }" />
      {{ series.label }}
    </button>
  </div>

  <div class="chart-wrap" :data-testid="ids.chart">
    <svg
      :viewBox="`0 0 ${dailyWidth} ${DAILY_H}`"
      role="img"
      :aria-label="label"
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
        :data-testid="ids.segment"
        :data-series="segment.label"
      />
      <text
        v-for="(day, index) in data.days"
        :key="`tick-${day}`"
        :x="dayX(index) + DAY_SLOT / 2"
        :y="DAILY_H - 8"
        text-anchor="middle"
        font-size="9"
        :style="{ fill: 'var(--muted, #5c6b7a)' }"
      >
        {{ day.slice(5) }}
      </text>
      <rect
        v-for="(day, index) in data.days"
        :key="`hit-${day}`"
        :x="dayX(index)"
        :y="DAILY_TOP"
        :width="DAY_SLOT"
        :height="DAILY_H - DAILY_AXIS - DAILY_TOP"
        fill="transparent"
        :data-testid="ids.day"
        :data-day="day"
        @mouseenter="hoverDay = index"
        @mouseleave="hoverDay = null"
      />
    </svg>
    <div
      v-if="hoverDay !== null"
      class="chart-tooltip"
      :data-testid="ids.tooltip"
    >
      <strong>{{ data.days[hoverDay] }}</strong>
      <div v-for="series in visibleSeries" :key="series.label">
        {{ series.label }}: {{ series.counts[hoverDay] ?? 0 }}
      </div>
    </div>
  </div>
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
</style>
