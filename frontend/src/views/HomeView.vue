<script setup lang="ts">
import { computed, onMounted, onUnmounted } from 'vue'
import { RouterLink } from 'vue-router'

import { useOverviewStore } from '../stores/overview'
import { useSessionStore } from '../stores/session'
import { sectionCards, type EntityCounts } from '../utils/sectionCards'
import { formatTime, isStale } from '../utils/format'
import StatsCharts from '../components/StatsCharts.vue'

const session = useSessionStore()
const overview = useOverviewStore()

const counts = computed(
  () =>
    (overview.data?.entities ?? {}) as Record<string, EntityCounts | undefined>,
)

const cards = computed(() => sectionCards(counts.value))

const allEmpty = computed(() => cards.value.every((card) => card.total === 0))

const revision = computed(() => overview.data?.data_revision ?? null)
const stale = computed(() => isStale(revision.value))
const diagnostics = computed(
  () => (overview.data?.diagnostics ?? {}) as Record<string, number>,
)
const artifacts = computed(
  () => (overview.data?.artifacts ?? {}) as Record<string, number>,
)
/** Gift workflow counts; absent until the backend ships the block. */
const gift = computed(() => overview.data?.gift_tracking ?? null)

const seasonName = computed(() => session.season?.name ?? overview.season ?? '')

function retry() {
  void overview.refresh(seasonName.value)
}

onMounted(async () => {
  if (!session.season) await session.loadSeason()
  await overview.refresh(seasonName.value)
  overview.startPolling(seasonName.value)
})

onUnmounted(() => overview.stopPolling())
</script>

<template>
  <section>
    <div class="status-line" style="justify-content: space-between">
      <h1>Season overview</h1>
      <button type="button" :disabled="overview.loading" @click="retry">
        Refresh
      </button>
    </div>

    <p v-if="overview.loading && !overview.data" data-testid="overview-loading">
      Loading overview…
    </p>
    <p
      v-else-if="overview.error"
      class="error-text"
      role="alert"
      data-testid="overview-error"
    >
      Overview failed: {{ overview.error }}.
      <button type="button" @click="retry">Retry</button>
    </p>

    <template v-else-if="overview.data">
      <div
        class="card"
        :class="{ 'diff-changed': stale }"
        data-testid="overview-revision"
      >
        <strong>Data revision:</strong>
        {{ revision ? formatTime(revision) : 'none recorded' }}
        <span
          v-if="stale"
          data-testid="overview-stale"
          class="badge check-bad"
        >
          stale — no recent data load/edit
        </span>
        <span v-else class="badge check-ok">fresh</span>
        <span class="muted">
          · last loaded {{ formatTime(overview.lastLoaded?.toISOString()) }}
        </span>
      </div>

      <p v-if="allEmpty" class="card" data-testid="overview-empty">
        No data loaded for this season yet. Run an acquire/import job first.
      </p>

      <div class="grid" data-testid="overview-cards" style="margin-top: 1rem">
        <RouterLink
          v-for="card in cards"
          :key="card.entity"
          :to="card.to"
          class="card"
          style="text-decoration: none; color: inherit"
        >
          <h2 style="margin-top: 0">{{ card.label }}</h2>
          <p style="font-size: 1.6rem; margin: 0">
            {{ card.valid }}
            <span class="muted" style="font-size: 0.9rem">
              valid {{ card.unit }}
            </span>
          </p>
          <p
            v-if="card.entity !== 'duplication'"
            class="muted"
            style="margin: 0"
          >
            {{ card.total }} total {{ card.unit }}
          </p>
          <ul style="list-style: none; padding: 0; margin: 0.5rem 0 0">
            <li
              v-for="status in card.statuses"
              :key="status.key"
              style="display: flex; justify-content: space-between"
            >
              <span>
                <span
                  class="badge"
                  :class="`status-${status.key.replaceAll('_', '-')}`"
                  >{{ status.label }}</span
                >
              </span>
              <span>{{ status.count }}</span>
            </li>
          </ul>
          <p class="muted" style="margin: 0.5rem 0 0">{{ card.note }}</p>
        </RouterLink>

        <RouterLink
          to="/registry"
          class="card"
          style="text-decoration: none; color: inherit"
        >
          <h2 style="margin-top: 0">Diagnostics</h2>
          <ul style="list-style: none; padding: 0; margin: 0">
            <li>
              duplicate groups:
              <strong>{{ diagnostics.duplicate_groups ?? 0 }}</strong>
            </li>
            <li>
              DOB conflicts:
              <strong>{{ diagnostics.dob_conflicts ?? 0 }}</strong>
            </li>
            <li>
              email checks: <strong>{{ diagnostics.email_checks ?? 0 }}</strong>
            </li>
            <li>
              address checks:
              <strong>{{ diagnostics.address_checks ?? 0 }}</strong>
            </li>
            <li>
              phone checks: <strong>{{ diagnostics.phone_checks ?? 0 }}</strong>
            </li>
          </ul>
        </RouterLink>

        <RouterLink
          to="/dispatch"
          class="card"
          style="text-decoration: none; color: inherit"
        >
          <h2 style="margin-top: 0">Dispatch</h2>
          <p v-if="Object.keys(artifacts).length === 0" class="muted">
            No artifacts registered.
          </p>
          <ul style="list-style: none; padding: 0; margin: 0">
            <li v-for="(count, kind) in artifacts" :key="kind">
              {{ kind }}: <strong>{{ count }}</strong>
            </li>
          </ul>
        </RouterLink>

        <RouterLink
          to="/gift-tracking"
          class="card"
          style="text-decoration: none; color: inherit"
          data-testid="overview-gift-drop-off"
        >
          <h2 style="margin-top: 0">Gift drop-off</h2>
          <p style="font-size: 1.6rem; margin: 0">
            {{ gift?.children_dropped_off ?? 0 }}
            <span class="muted" style="font-size: 0.9rem">
              / {{ gift?.children_total ?? 0 }} children
            </span>
          </p>
          <p class="muted" style="margin: 0">
            dropped off · checked &amp; ready
            {{ gift?.children_ready ?? 0 }} / {{ gift?.children_total ?? 0 }}
          </p>
          <p class="muted" style="margin: 0">
            awaiting
            {{
              (gift?.children_total ?? 0) - (gift?.children_dropped_off ?? 0)
            }}
          </p>
        </RouterLink>

        <RouterLink
          to="/gift-tracking"
          class="card"
          style="text-decoration: none; color: inherit"
          data-testid="overview-gift-pickup"
        >
          <h2 style="margin-top: 0">Gift pickup</h2>
          <p style="font-size: 1.6rem; margin: 0">
            {{ gift?.families_picked_up ?? 0 }}
            <span class="muted" style="font-size: 0.9rem">
              / {{ gift?.families_total ?? 0 }} families
            </span>
          </p>
          <p class="muted" style="margin: 0">
            picked up · children picked up
            {{ gift?.children_picked_up ?? 0 }} / {{ gift?.children_total ?? 0 }}
          </p>
          <p class="muted" style="margin: 0">
            not picked up
            {{
              (gift?.children_total ?? 0) - (gift?.children_picked_up ?? 0)
            }}
          </p>
        </RouterLink>
      </div>

      <div class="card" style="margin-top: 1rem">
        <StatsCharts :season="seasonName" />
      </div>
    </template>
  </section>
</template>
