<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'

import { listEntities, type Entity } from '../api/audit'
import { useAuditNav } from '../composables/useAuditNav'
import { useSessionStore } from '../stores/session'
import { STATUSES, checkClass, checkLabel } from '../utils/status'
import { formatTime } from '../utils/format'
import AuditBackLink from '../components/AuditBackLink.vue'
import CheckInfoPopup from '../components/CheckInfoPopup.vue'
import StatusBadge from '../components/StatusBadge.vue'

const props = defineProps<{
  segment: 'sponsors' | 'families' | 'children'
}>()

const route = useRoute()
const router = useRouter()
const session = useSessionStore()

/** URL segment -> API entity name. */
const ENTITY: Record<'sponsors' | 'families' | 'children', Entity> = {
  sponsors: 'sponsor',
  families: 'family',
  children: 'child',
}

/** Entity key column on the wire. */
const KEY_FIELD: Record<Entity, string> = {
  sponsor: 'sponsor_id',
  family: 'family_id',
  child: 'zite_record_id',
}

const entity = computed(() => ENTITY[props.segment])
const rows = ref<Record<string, unknown>[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(50)
const query = ref('')
const status = ref<string>('all')
const ignore = ref<string>('any')
const sponsored = ref<string>('any')
const dupPending = ref<string>('any')
const loading = ref(false)
const error = ref<string | null>(null)

/** Tri-state chip values -> API boolean (any = omit the param). */
function triState(value: string): boolean | undefined {
  return value === 'any' ? undefined : value === 'yes'
}

const totalPages = computed(() =>
  Math.max(1, Math.ceil(total.value / pageSize.value)),
)
const seasonName = computed(() => session.season?.name ?? '')
/** The filters travel in the URL, so a detail link carries them. */
const { query: carriedQuery } = useAuditNav(() => `/registry/${props.segment}`)

function keyOf(row: Record<string, unknown>): string {
  return String(row[KEY_FIELD[entity.value]] ?? '')
}

function displayName(row: Record<string, unknown>): string {
  const name = [row.first_name, row.last_name]
    .filter((part) => part !== null && part !== undefined && part !== '')
    .join(' ')
  return (
    name || String(row.primary_email ?? row.email ?? row[KEY_FIELD[entity.value]])
  )
}

function emailOf(row: Record<string, unknown>): string {
  return String(row.primary_email ?? row.email ?? '')
}

/** The check-info popup's target row (family/sponsor only). */
const checksOpen = ref(false)
const checksTarget = ref<{ entity: 'family' | 'sponsor'; key: string } | null>(
  null,
)

/** Open the check-info popup from one of the row's validation badges. */
function openChecks(row: Record<string, unknown>): void {
  if (entity.value === 'child') return
  checksTarget.value = {
    entity: entity.value as 'family' | 'sponsor',
    key: keyOf(row),
  }
  checksOpen.value = true
}

function detailTo(row: Record<string, unknown>): string {
  const path =
    entity.value === 'sponsor'
      ? `/registry/sponsors/${keyOf(row)}`
      : entity.value === 'family'
        ? `/registry/families/${keyOf(row)}`
        : `/registry/children/${keyOf(row)}`
  return carriedQuery.value ? `${path}?${carriedQuery.value}` : path
}

function isOrphan(row: Record<string, unknown>): boolean {
  return entity.value === 'child' && row.family_id === null
}

/** Family badge text: state plus sponsored/total children counts. */
/** Assignment-state indicator class: colour follows the match state. */
function familyStateClass(row: Record<string, unknown>): string {
  const state = String(row.assignment_state ?? 'unassigned')
  if (state === 'assigned') return 'check-ok'
  if (state === 'split' || state === 'partial') return 'check-warn'
  return 'check-unchecked'
}

function familyStateBadge(row: Record<string, unknown>): string {
  const state = String(row.assignment_state ?? 'unassigned')
  const counts = `${Number(row.sponsored_children ?? 0)}/${Number(row.total_children ?? 0)}`
  if (state === 'split') return `split (${counts} sponsored)`
  if (state === 'partial') return `partial (${counts} sponsored)`
  if (state === 'assigned') return `all sponsored (${counts})`
  return `unassigned (${counts})`
}

/** Sponsor match indicator class: colour follows the quota state. */
function sponsorMatchClass(row: Record<string, unknown>): string {
  if (row.fully_matched === true) return 'check-ok'
  return row.remaining === null || row.remaining === undefined
    ? 'check-bad'
    : 'check-warn'
}

/** Sponsor badge text: match state plus remaining quota. */
function sponsorMatchBadge(row: Record<string, unknown>): string {
  if (row.fully_matched === true) return 'fully matched'
  const remaining = row.remaining
  return remaining === null || remaining === undefined
    ? 'unmatched'
    : `${Number(remaining)} remaining`
}

/** Read the list's filters and page back out of the URL. */
function readUrl(): void {
  query.value = String(route.query.q ?? '')
  status.value = String(route.query.status ?? 'all')
  ignore.value = String(route.query.ignore ?? 'any')
  sponsored.value = String(route.query.sponsored ?? 'any')
  dupPending.value = String(route.query.duplicate_pending ?? 'any')
  page.value = Math.max(1, Number(route.query.page ?? 1) || 1)
  pageSize.value = Math.max(1, Number(route.query.page_size ?? 50) || 50)
}

/** Write the list's filters and page into the URL. */
function writeUrl(): void {
  const next: Record<string, string> = {}
  if (query.value) next.q = query.value
  if (status.value !== 'all') next.status = status.value
  if (ignore.value !== 'any') next.ignore = ignore.value
  if (sponsored.value !== 'any') next.sponsored = sponsored.value
  if (dupPending.value !== 'any') next.duplicate_pending = dupPending.value
  if (page.value > 1) next.page = String(page.value)
  if (pageSize.value !== 50) next.page_size = String(pageSize.value)
  void router.replace({ path: route.path, query: next })
}

async function load(): Promise<void> {
  if (!seasonName.value) {
    error.value = 'No active season loaded.'
    return
  }
  loading.value = true
  error.value = null
  try {
    const result = await listEntities(seasonName.value, entity.value, {
      page: page.value,
      page_size: pageSize.value,
      q: query.value,
      status: status.value,
      ignore: triState(ignore.value),
      sponsored: triState(sponsored.value),
      duplicate_pending: triState(dupPending.value),
    })
    rows.value = result.items as Record<string, unknown>[]
    total.value = result.total
  } catch (failure) {
    error.value =
      failure instanceof Error ? failure.message : 'list request failed'
  } finally {
    loading.value = false
  }
}

function submitSearch(): void {
  page.value = 1
  writeUrl()
}

function setStatus(next: string): void {
  status.value = next
  page.value = 1
  writeUrl()
}

function setFilter(field: 'ignore' | 'sponsored' | 'dupPending', next: string): void {
  if (field === 'ignore') ignore.value = next
  else if (field === 'sponsored') sponsored.value = next
  else dupPending.value = next
  page.value = 1
  writeUrl()
}

function go(next: number): void {
  page.value = Math.min(Math.max(1, next), totalPages.value)
  writeUrl()
}

watch(
  () => route.fullPath,
  () => {
    readUrl()
    void load()
  },
)

onMounted(() => {
  readUrl()
  void load()
})
</script>

<template>
  <section>
    <div class="status-line" style="justify-content: space-between">
      <div class="status-line">
        <AuditBackLink to="/registry" label="Registry" />
        <h1 style="text-transform: capitalize">{{ props.segment }}</h1>
      </div>
    </div>

    <form class="filters" @submit.prevent="submitSearch">
      <input
        v-model="query"
        type="search"
        name="q"
        placeholder="Search all fields (fuzzy)"
        aria-label="Search"
      />
      <button type="submit">Search</button>
      <span class="muted" data-testid="list-total">{{ total }} rows</span>
    </form>

    <div class="filters" role="group" aria-label="Status filter">
      <button
        type="button"
        class="chip"
        :aria-pressed="status === 'all'"
        @click="setStatus('all')"
      >
        all
      </button>
      <button
        v-for="option in STATUSES"
        :key="option"
        type="button"
        class="chip"
        :aria-pressed="status === option"
        @click="setStatus(option)"
      >
        {{ option.replaceAll('_', ' ') }}
      </button>
    </div>

    <div class="filters" role="group" aria-label="Row filters">
      <span
        v-for="filter in [
          { field: 'ignore', label: 'ignored', value: ignore },
          {
            field: 'sponsored',
            label: entity === 'sponsor' ? 'fully matched' : 'sponsored',
            value: sponsored,
          },
          { field: 'dupPending', label: 'dup pending', value: dupPending },
        ]"
        :key="filter.field"
        class="filters"
        role="group"
        :aria-label="filter.label"
      >
        <span class="muted">{{ filter.label }}</span>
        <button
          v-for="option in ['any', 'yes', 'no']"
          :key="option"
          type="button"
          class="chip"
          :aria-pressed="filter.value === option"
          @click="setFilter(filter.field as 'ignore' | 'sponsored' | 'dupPending', option)"
        >
          {{ option }}
        </button>
      </span>
    </div>

    <p v-if="loading" role="status">Loading {{ props.segment }}…</p>
    <p v-else-if="error" class="error-text" role="alert" data-testid="list-error">
      {{ error }} <button type="button" @click="load">Retry</button>
    </p>
    <p v-else-if="rows.length === 0" class="muted" data-testid="list-empty">
      No matching {{ props.segment }}.
    </p>

    <table v-else class="data">
      <thead>
        <tr>
          <th>Status</th>
          <th>Key</th>
          <th>Name</th>
          <th>Email</th>
          <th v-if="entity === 'child'">Family</th>
          <th v-if="entity === 'child'">Angel ID</th>
          <th v-if="entity === 'child'">Children in family</th>
          <th v-if="entity === 'family'">Children</th>
          <th v-if="entity !== 'child'">Validation</th>
          <th>Indicators</th>
          <th>Last updated</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="keyOf(row)">
          <td><StatusBadge :status="String(row.status ?? 'new')" /></td>
          <td>
            <RouterLink :to="detailTo(row)">{{ keyOf(row) }}</RouterLink>
          </td>
          <td>{{ displayName(row) }}</td>
          <td>{{ emailOf(row) }}</td>
          <td v-if="entity === 'child'">
            <RouterLink
              v-if="row.family_id !== null"
              :to="`/registry/families/${row.family_id}`"
            >
              {{ row.family_id }}
            </RouterLink>
            <span v-else class="badge status-ignored">orphan</span>
          </td>
          <td v-if="entity === 'child'">{{ row.angel_id || '—' }}</td>
          <td v-if="entity === 'child'">
            {{ Number(row.family_child_count ?? 0) }}
          </td>
          <td v-if="entity === 'family'">
            {{ Number(row.child_count ?? 0) }}
          </td>
          <td v-if="entity !== 'child'" data-testid="validation">
            <button
              type="button"
              class="badge"
              :class="checkClass(row.email_status)"
              title="Show email check details"
              @click="openChecks(row)"
            >
              email: {{ checkLabel(row.email_status) }}
            </button>
            <button
              v-if="entity === 'family'"
              type="button"
              class="badge"
              :class="checkClass(row.address_status)"
              title="Show address check details"
              @click="openChecks(row)"
            >
              address: {{ checkLabel(row.address_status) }}
            </button>
            <button
              type="button"
              class="badge"
              :class="checkClass(row.phone_status)"
              title="Show phone check details"
              @click="openChecks(row)"
            >
              phone: {{ checkLabel(row.phone_status) }}
            </button>
            <button
              v-if="entity === 'family' && row.phone_secondary_status"
              type="button"
              class="badge"
              :class="checkClass(row.phone_secondary_status)"
              title="Show phone check details"
              @click="openChecks(row)"
            >
              phone 2: {{ checkLabel(row.phone_secondary_status) }}
            </button>
          </td>
          <td>
            <span v-if="row.ignore === true" class="badge status-ignored">ignored</span>
            <span v-if="isOrphan(row)" class="badge status-ignored">orphan</span>
            <span v-if="row.potential_duplicate === true" class="badge check-warn">
              possible duplicate
            </span>
            <span v-if="row.raw_missing === true" class="badge check-warn">
              raw missing
            </span>
            <span
              v-if="row.duplicate_pending === true"
              class="badge check-warn"
              data-testid="duplicate-pending"
            >
              duplicate pending audit
            </span>
            <!-- sponsorship indicators (issue 3) -->
            <span
              v-if="entity === 'child'"
              class="badge"
              :class="row.sponsored === true ? 'check-ok' : 'check-unchecked'"
              data-testid="sponsored-indicator"
            >
              {{ row.sponsored === true ? 'sponsored' : 'unsponsored' }}
            </span>
            <span
              v-if="entity === 'family' && row.assignment_state"
              class="badge"
              :class="familyStateClass(row)"
              data-testid="family-state-indicator"
            >
              {{ familyStateBadge(row) }}
            </span>
            <span
              v-if="entity === 'sponsor' && row.fully_matched !== undefined"
              class="badge"
              :class="sponsorMatchClass(row)"
              data-testid="sponsor-match-indicator"
            >
              {{ sponsorMatchBadge(row) }}
            </span>
          </td>
          <td class="muted">
            {{ row.last_updated_by ?? '—' }}<br />
            {{ formatTime(row.last_updated_at as string | undefined) }}
          </td>
        </tr>
      </tbody>
    </table>

    <div class="pagination">
      <button type="button" :disabled="page <= 1" @click="go(page - 1)">
        Previous
      </button>
      <span data-testid="list-page">
        Page {{ page }} of {{ totalPages }} ({{ total }} total)
      </span>
      <button
        type="button"
        :disabled="page >= totalPages"
        @click="go(page + 1)"
      >
        Next
      </button>
      <label class="muted">
        Page size
        <select v-model.number="pageSize" @change="submitSearch">
          <option :value="25">25</option>
          <option :value="50">50</option>
          <option :value="100">100</option>
        </select>
      </label>
    </div>

    <p class="muted" style="margin-top: 0.75rem">
      Ignored, orphaned and raw-missing rows stay visible. A “raw missing”
      badge marks a row whose source record is absent from the current raw snapshot.
    </p>

    <CheckInfoPopup
      :open="checksOpen"
      :entity="checksTarget?.entity ?? 'family'"
      :entity-key="checksTarget?.key ?? ''"
      @close="checksOpen = false"
    />
  </section>
</template>
