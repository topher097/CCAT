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

/** Toggle ID confirmation from the table; row navigation is suppressed. */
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
      Track gift drop-off, readiness and pickup for each family. Click a row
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

    <table v-else class="data">
      <thead>
        <tr>
          <th>Family ID</th>
          <th>Primary First Name</th>
          <th>Primary Last Name</th>
          <th>Primary Email</th>
          <th>Primary Phone</th>
          <th>Secondary Name</th>
          <th>Secondary Email</th>
          <th>Secondary Phone</th>
          <th>Pickup Location</th>
          <th>Sponsor ID</th>
          <th>Assigned Angel IDs</th>
          <th>Num Children</th>
          <th>Dates Called</th>
          <th>Date Pickup</th>
          <th>ID Confirmation</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="row in rows"
          :key="row.family_id"
          style="cursor: pointer"
          data-testid="gift-row"
          tabindex="0"
          role="button"
          @click="openFamily(row)"
          @keydown.enter.prevent="openFamily(row)"
          @keydown.space.prevent="openFamily(row)"
        >
          <td>{{ row.family_id }}</td>
          <td>{{ row.primary_first_name || '—' }}</td>
          <td>{{ row.primary_last_name || '—' }}</td>
          <td>
            <span>{{ row.primary_email || '—' }}</span>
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
          </td>
          <td>
            <span>{{ row.primary_phone || '—' }}</span>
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
          </td>
          <td>{{ row.secondary_name || '—' }}</td>
          <td>
            <span>{{ row.secondary_email || '—' }}</span>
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
          </td>
          <td>
            <span>{{ row.secondary_phone || '—' }}</span>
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
          </td>
          <td>{{ row.pickup_location || '—' }}</td>
          <td>
            <template v-if="(row.sponsor_ids ?? []).length">
              <template v-for="(id, index) in row.sponsor_ids" :key="id">
                <span v-if="index > 0">, </span>
                <RouterLink
                  :to="`/audit/sponsors/${id}`"
                  @click.stop
                >{{ id }}</RouterLink>
              </template>
            </template>
            <span v-else>—</span>
          </td>
          <td>
            {{ (row.assigned_angel_ids ?? []).join(', ') || '—' }}
          </td>
          <td>{{ row.num_children }}</td>
          <td>
            <template v-if="(row.calls ?? []).length">
              <div
                v-for="call in row.calls"
                :key="call.id"
                class="call-entry"
              >
                {{ formatCall(call) }}
              </div>
            </template>
            <span v-else>—</span>
          </td>
          <td>{{ formatPickup(row) }}</td>
          <td @click.stop>
            <label
              class="status-line"
              :title="
                canEdit
                  ? 'Confirm the family ID was checked'
                  : 'Only coordinators and admins can change this'
              "
            >
              <input
                type="checkbox"
                :checked="row.id_confirmation"
                :disabled="!canEdit || savingId === row.family_id"
                :aria-label="`ID confirmed for family ${row.family_id}`"
                @change="toggleConfirmation(row, $event)"
              />
              <span class="muted">
                {{ row.id_confirmation ? 'yes' : 'no' }}
              </span>
            </label>
          </td>
        </tr>
      </tbody>
    </table>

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
.call-entry {
  white-space: nowrap;
}
</style>
