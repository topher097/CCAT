<script setup lang="ts">
/** /gift-tracking: searchable family gift workflow list. */

import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'

import { ApiError } from '../api/client'
import {
  listGiftTracking,
  patchGiftTracking,
  type GiftCallView,
  type GiftTrackingListRow,
  type GiftTrackingProgress,
} from '../api/gift-tracking'
import CheckInfoPopup from '../components/CheckInfoPopup.vue'
import GiftTrackingModal from './GiftTrackingModal.vue'
import { useSessionStore } from '../stores/session'
import { STATUSES, checkClass, checkLabel } from '../utils/status'

const PAGE_SIZE = 50

/** Sortable columns, in table order; keys match the API's `sort` values. */
const SORT_OPTIONS = [
  { key: 'family_id', label: 'Family ID' },
  { key: 'primary_first_name', label: 'Primary First Name' },
  { key: 'primary_last_name', label: 'Primary Last Name' },
  { key: 'primary_email', label: 'Primary Email' },
  { key: 'primary_phone', label: 'Primary Phone' },
  { key: 'secondary_name', label: 'Secondary Name' },
  { key: 'secondary_email', label: 'Secondary Email' },
  { key: 'secondary_phone', label: 'Secondary Phone' },
  { key: 'pickup_location', label: 'Pickup Location' },
  { key: 'sponsor_ids', label: 'Sponsor IDs' },
  { key: 'assigned_angel_ids', label: 'Assigned Angel IDs' },
  { key: 'num_children', label: 'Num Children' },
  { key: 'dates_called', label: 'Dates Called' },
  { key: 'date_pickup', label: 'Date Pickup' },
  { key: 'id_confirmation', label: 'ID Confirmation' },
] as const

/** Tri-state filter values -> API boolean (any = omit the param). */
function triState(value: string): boolean | undefined {
  return value === 'any' ? undefined : value === 'yes'
}

/** done/pending filter values -> API string (any = omit the param). */
function progressState(value: string): GiftTrackingProgress | undefined {
  return value === 'any' ? undefined : (value as GiftTrackingProgress)
}

const session = useSessionStore()
const seasonName = computed(() => session.season?.name ?? '')
const canEdit = computed(() => session.hasRole('coordinator', 'admin'))

const rows = ref<GiftTrackingListRow[]>([])
const total = ref(0)
const page = ref(1)
const sort = ref<string>('family_id')
const order = ref<'asc' | 'desc'>('asc')
const query = ref('')
const status = ref('all')
const ignore = ref('any')
const sponsored = ref('any')
const location = ref('any')
const dropOff = ref('any')
const ready = ref('any')
const pickup = ref('any')
const loading = ref(false)
const error = ref<string | null>(null)
const actionError = ref<string | null>(null)
const savingId = ref<number | null>(null)
const modalOpen = ref(false)
const selectedFamilyId = ref<number | null>(null)
const checksOpen = ref(false)
const checksKey = ref('')

const totalPages = computed(() =>
  Math.max(1, Math.ceil(total.value / PAGE_SIZE)),
)

function fullName(row: GiftTrackingListRow): string {
  return [row.primary_first_name, row.primary_last_name]
    .filter(Boolean)
    .join(' ')
}

function formatCall(call: GiftCallView): string {
  return [call.contact, call.date, call.time].filter(Boolean).join(' ')
}

function formatPickup(row: GiftTrackingListRow): string {
  return [row.pickup_date, row.pickup_time].filter(Boolean).join(' ') || '—'
}

async function load(): Promise<void> {
  if (!seasonName.value) {
    error.value = 'No active season loaded.'
    return
  }
  loading.value = true
  error.value = null
  try {
    const result = await listGiftTracking(seasonName.value, {
      page: page.value,
      page_size: PAGE_SIZE,
      q: query.value.trim(),
      status: status.value,
      ignore: triState(ignore.value),
      sponsored: triState(sponsored.value),
      location: location.value,
      drop_off: progressState(dropOff.value),
      ready: progressState(ready.value),
      pickup: progressState(pickup.value),
      sort: sort.value,
      order: order.value,
    })
    rows.value = result.items ?? []
    total.value = result.total
  } catch (failure) {
    error.value =
      failure instanceof Error ? failure.message : 'list request failed'
  } finally {
    loading.value = false
  }
}

function applyFilters(): void {
  page.value = 1
  void load()
}

function submitSearch(): void {
  applyFilters()
}

function toggleOrder(): void {
  order.value = order.value === 'desc' ? 'asc' : 'desc'
  applyFilters()
}

function go(next: number): void {
  page.value = Math.min(Math.max(1, next), totalPages.value)
  void load()
}

/** Open the check-info popup from one of a row's validation badges. */
function openChecks(row: GiftTrackingListRow, event: Event): void {
  event.stopPropagation()
  checksKey.value = String(row.family_id)
  checksOpen.value = true
}

/** Toggle ID confirmation from the card; row navigation is suppressed. */
async function toggleConfirmation(
  row: GiftTrackingListRow,
  event: Event,
): Promise<void> {
  const target = event.target as HTMLInputElement
  event.stopPropagation()
  // The checkbox is its own state; a rejected toggle must not leave it lying.
  if (!canEdit.value || savingId.value !== null) {
    target.checked = row.id_confirmation
    return
  }
  const season = seasonName.value
  if (!season) {
    target.checked = row.id_confirmation
    return
  }
  savingId.value = row.family_id
  actionError.value = null
  try {
    const detail = await patchGiftTracking(
      season,
      row.family_id,
      { id_confirmation: !row.id_confirmation },
      row.row_version,
    )
    row.id_confirmation = detail.family.id_confirmation
    row.row_version = detail.family.row_version
  } catch (failure) {
    target.checked = row.id_confirmation
    if (failure instanceof ApiError && failure.status === 412) {
      actionError.value =
        'This row changed elsewhere. Reloading the latest values.'
      await load()
    } else {
      actionError.value =
        failure instanceof Error ? failure.message : 'Save failed.'
    }
  } finally {
    savingId.value = null
  }
}

function openFamily(row: GiftTrackingListRow): void {
  selectedFamilyId.value = row.family_id
  modalOpen.value = true
}

onMounted(() => void load())
</script>

<template>
  <section>
    <div class="status-line" style="justify-content: space-between">
      <h1 style="margin: 0">Gift Tracking</h1>
      <button type="button" :disabled="loading" @click="load">Refresh</button>
    </div>
    <p class="muted">
      Track gift drop-off, readiness and pickup for each family. Click a card
      to edit.
    </p>

    <form class="filters" @submit.prevent="submitSearch">
      <input
        v-model="query"
        type="search"
        name="q"
        placeholder="Search all fields (fuzzy)"
        aria-label="Search gift tracking"
      />
      <button type="submit">Search</button>
      <span class="muted" data-testid="gift-total">{{ total }} rows</span>
    </form>

    <div class="filters" role="group" aria-label="Gift tracking filters">
      <label class="muted">
        status
        <select v-model="status" name="status" @change="applyFilters">
          <option value="all">all</option>
          <option v-for="option in STATUSES" :key="option" :value="option">
            {{ option.replaceAll('_', ' ') }}
          </option>
        </select>
      </label>
      <label class="muted">
        ignored
        <select v-model="ignore" name="ignore" @change="applyFilters">
          <option value="any">any</option>
          <option value="yes">yes</option>
          <option value="no">no</option>
        </select>
      </label>
      <label class="muted">
        sponsored
        <select v-model="sponsored" name="sponsored" @change="applyFilters">
          <option value="any">any</option>
          <option value="yes">yes</option>
          <option value="no">no</option>
        </select>
      </label>
      <label class="muted">
        pickup location
        <select v-model="location" name="location" @change="applyFilters">
          <option value="any">any</option>
          <option value="hancock">Hancock</option>
          <option value="calumet">Calumet</option>
        </select>
      </label>
      <label class="muted">
        drop-off
        <select v-model="dropOff" name="drop_off" @change="applyFilters">
          <option value="any">any</option>
          <option value="done">done</option>
          <option value="pending">pending</option>
        </select>
      </label>
      <label class="muted">
        ready
        <select v-model="ready" name="ready" @change="applyFilters">
          <option value="any">any</option>
          <option value="done">done</option>
          <option value="pending">pending</option>
        </select>
      </label>
      <label class="muted">
        pickup
        <select v-model="pickup" name="pickup" @change="applyFilters">
          <option value="any">any</option>
          <option value="done">done</option>
          <option value="pending">pending</option>
        </select>
      </label>
    </div>

    <div class="filters" role="group" aria-label="Gift tracking sort">
      <label class="muted">
        sort by
        <select v-model="sort" name="sort" @change="applyFilters">
          <option
            v-for="option in SORT_OPTIONS"
            :key="option.key"
            :value="option.key"
          >
            {{ option.label }}
          </option>
        </select>
      </label>
      <button
        type="button"
        name="sort-order"
        data-testid="gift-sort-order"
        @click="toggleOrder"
      >
        {{ order === 'desc' ? '▼ Descending' : '▲ Ascending' }}
      </button>
    </div>

    <p
      v-if="actionError"
      class="error-text"
      role="alert"
      data-testid="gift-action-error"
    >
      {{ actionError }}
    </p>

    <p v-if="loading && rows.length === 0" role="status">
      Loading gift tracking…
    </p>
    <p v-else-if="error" class="error-text" role="alert" data-testid="gift-error">
      {{ error }} <button type="button" @click="load">Retry</button>
    </p>
    <p v-else-if="rows.length === 0" class="muted" data-testid="gift-empty">
      No matching families.
    </p>

    <div v-else class="gift-list">
      <article
        v-for="row in rows"
        :key="row.family_id"
        class="gift-card"
        data-testid="gift-row"
        tabindex="0"
        role="button"
        @click="openFamily(row)"
        @keydown.enter.prevent="openFamily(row)"
        @keydown.space.prevent="openFamily(row)"
      >
        <div class="gift-card-header">
          <span class="gift-card-title">
            <span class="muted">#{{ row.family_id }}</span>
            {{ fullName(row) || '—' }}
          </span>
          <span class="badge">{{ row.pickup_location || '—' }}</span>
          <span class="muted">{{ row.num_children }} children</span>
          <label
            class="status-line"
            :title="
              canEdit
                ? 'Confirm the family ID was checked'
                : 'Only coordinators and admins can change this'
            "
            @click.stop
          >
            <input
              type="checkbox"
              :checked="row.id_confirmation"
              :disabled="!canEdit || savingId === row.family_id"
              :aria-label="`ID confirmed for family ${row.family_id}`"
              @change="toggleConfirmation(row, $event)"
            />
            <span class="muted">
              ID {{ row.id_confirmation ? 'confirmed' : 'unconfirmed' }}
            </span>
          </label>
        </div>

        <div class="gift-detail">
          <div class="gift-field" data-testid="gift-field-primary-email">
            <span class="gift-label">Primary Email</span>
            <span class="gift-value">{{ row.primary_email || '—' }}</span>
            <button
              v-if="row.primary_email"
              type="button"
              class="badge"
              :class="checkClass(row.email_status)"
              title="Show email check details"
              @click="openChecks(row, $event)"
            >
              email: {{ checkLabel(row.email_status) }}
            </button>
          </div>
          <div class="gift-field" data-testid="gift-field-primary-phone">
            <span class="gift-label">Primary Phone</span>
            <span class="gift-value">{{ row.primary_phone || '—' }}</span>
            <button
              v-if="row.primary_phone"
              type="button"
              class="badge"
              :class="checkClass(row.phone_status)"
              title="Show phone check details"
              @click="openChecks(row, $event)"
            >
              phone: {{ checkLabel(row.phone_status) }}
            </button>
          </div>
          <div class="gift-field" data-testid="gift-field-secondary-name">
            <span class="gift-label">Secondary Name</span>
            <span class="gift-value">{{ row.secondary_name || '—' }}</span>
          </div>
          <div class="gift-field" data-testid="gift-field-secondary-email">
            <span class="gift-label">Secondary Email</span>
            <span class="gift-value">{{ row.secondary_email || '—' }}</span>
            <button
              v-if="row.secondary_email"
              type="button"
              class="badge"
              :class="checkClass(row.secondary_email_status)"
              title="Show email check details"
              @click="openChecks(row, $event)"
            >
              email: {{ checkLabel(row.secondary_email_status) }}
            </button>
          </div>
          <div class="gift-field" data-testid="gift-field-secondary-phone">
            <span class="gift-label">Secondary Phone</span>
            <span class="gift-value">{{ row.secondary_phone || '—' }}</span>
            <button
              v-if="row.secondary_phone"
              type="button"
              class="badge"
              :class="checkClass(row.phone_secondary_status)"
              title="Show phone check details"
              @click="openChecks(row, $event)"
            >
              phone 2: {{ checkLabel(row.phone_secondary_status) }}
            </button>
          </div>
          <div class="gift-field" data-testid="gift-field-sponsor-ids">
            <span class="gift-label">Sponsor IDs</span>
            <span class="gift-value">
              <template v-if="(row.sponsor_ids ?? []).length">
                <template v-for="(id, index) in row.sponsor_ids" :key="id">
                  <span v-if="index > 0">, </span>
                  <RouterLink
                    :to="`/registry/sponsors/${id}`"
                    @click.stop
                  >{{ id }}</RouterLink>
                </template>
              </template>
              <template v-else>—</template>
            </span>
          </div>
          <div class="gift-field" data-testid="gift-field-assigned-angel-ids">
            <span class="gift-label">Assigned Angel IDs</span>
            <span
              v-if="(row.assigned_angels ?? []).length"
              class="gift-value gift-chips"
            >
              <span
                v-for="angel in row.assigned_angels"
                :key="angel.angel_id"
                class="badge"
                :class="angel.dropped_off ? 'check-ok' : 'check-bad'"
                :title="
                  angel.dropped_off
                    ? 'Gift dropped off'
                    : 'Gift not dropped off'
                "
                data-testid="angel-chip"
              >{{ angel.angel_id }}</span>
            </span>
            <span
              v-else-if="(row.assigned_angel_ids ?? []).length"
              class="gift-value"
            >{{ (row.assigned_angel_ids ?? []).join(', ') }}</span>
            <span v-else class="gift-value">—</span>
          </div>
          <div class="gift-field" data-testid="gift-field-dates-called">
            <span class="gift-label">Dates Called</span>
            <span class="gift-value">
              <template v-if="(row.calls ?? []).length">
                <span
                  v-for="call in row.calls"
                  :key="call.id"
                  class="call-entry"
                >
                  {{ formatCall(call) }}
                </span>
              </template>
              <template v-else>—</template>
            </span>
          </div>
          <div class="gift-field" data-testid="gift-field-date-pickup">
            <span class="gift-label">Date Pickup</span>
            <span class="gift-value">{{ formatPickup(row) }}</span>
          </div>
        </div>
      </article>
    </div>

    <div class="pagination">
      <button type="button" :disabled="page <= 1" @click="go(page - 1)">
        Previous
      </button>
      <span data-testid="gift-page">
        Page {{ page }} of {{ totalPages }} ({{ total }} total)
      </span>
      <button
        type="button"
        :disabled="page >= totalPages"
        @click="go(page + 1)"
      >
        Next
      </button>
    </div>

    <GiftTrackingModal
      :open="modalOpen"
      :family-id="selectedFamilyId"
      @close="modalOpen = false"
      @saved="load"
    />

    <CheckInfoPopup
      :open="checksOpen"
      entity="family"
      :entity-key="checksKey"
      @close="checksOpen = false"
    />
  </section>
</template>

<style scoped>
.gift-list {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
}

.gift-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 0.45rem 0.6rem;
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.gift-card:hover,
.gift-card:focus-visible {
  border-color: var(--accent);
  box-shadow: 0 4px 12px rgba(18, 50, 79, 0.12);
}

.gift-card:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

.gift-card-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
  margin-bottom: 0.35rem;
}

.gift-card-title {
  font-weight: 600;
  color: var(--heading);
}

.gift-detail {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr));
  gap: 0.25rem 0.75rem;
}

.gift-field {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.05rem;
}

/* Badges sit under their value, never beside it. */
.gift-field .badge {
  align-self: flex-start;
}

.gift-label {
  font-size: 0.7rem;
  text-transform: uppercase;
  letter-spacing: 0.03em;
  color: var(--muted);
}

.gift-value {
  overflow-wrap: anywhere;
}

.gift-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 0.2rem;
}

.call-entry {
  display: block;
  white-space: nowrap;
}
</style>
