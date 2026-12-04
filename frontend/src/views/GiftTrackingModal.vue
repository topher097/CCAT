<script setup lang="ts">
/** Per-family gift workflow popup: dates, calls and ID confirmation. */

import { computed, nextTick, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'

import { ApiError } from '../api/client'
import {
  getGiftTracking,
  patchGiftTracking,
  type GiftTrackingDetail,
  type GiftTrackingListRow,
  type GiftTrackingPatch,
} from '../api/gift-tracking'
import CheckInfoPopup from '../components/CheckInfoPopup.vue'
import ConfirmDialog from '../components/ConfirmDialog.vue'
import { useDirtyGuard } from '../composables/useDirtyGuard'
import { useSessionStore } from '../stores/session'
import { checkClass, checkLabel } from '../utils/status'
import { formatTime } from '../utils/format'

const props = defineProps<{
  open: boolean
  familyId: number | null
}>()

const emit = defineEmits<{ close: []; saved: [] }>()

type ChildForm = {
  zite_record_id: string
  first_name: string
  dob: string | null
  age_at_xmas: number | null
  assigned_sponsor_id: number | null
  assigned_sponsor_name: string | null
  dropped_off_date: string
  dropped_off_time: string
  ready_date: string
  ready_time: string
}

type StagedCall = {
  contact: 'primary' | 'secondary'
  date: string
  time: string
}

const session = useSessionStore()
const canEdit = computed(() => session.hasRole('coordinator', 'admin'))
const seasonName = computed(() => session.season?.name ?? '')

const dialog = ref<HTMLDivElement | null>(null)
const family = ref<GiftTrackingListRow | null>(null)
const children = ref<ChildForm[]>([])
const version = ref(0)
const idConfirmation = ref(false)
const pickupDate = ref('')
const pickupTime = ref('')
const stagedCalls = ref<StagedCall[]>([])
const newCallContact = ref<'primary' | 'secondary'>('primary')
const newCallDate = ref('')
const newCallTime = ref('')
const loadedSnapshot = ref('')
const loading = ref(false)
const saving = ref(false)
const error = ref<string | null>(null)
const saveError = ref<string | null>(null)
const conflict = ref<string | null>(null)
const notice = ref<string | null>(null)
const closeConfirm = ref(false)
const checksOpen = ref(false)
const checksKey = ref('')
let opener: HTMLElement | null = null

const primaryName = computed(() => {
  const row = family.value
  return [row?.primary_first_name, row?.primary_last_name]
    .filter(Boolean)
    .join(' ')
})

const secondaryName = computed(() => family.value?.secondary_name ?? '')

/** Second contact block only exists when one of its fields does. */
const hasSecondary = computed(() => {
  const row = family.value
  return Boolean(
    row?.secondary_name || row?.secondary_email || row?.secondary_phone,
  )
})

const title = computed(() => {
  const row = family.value
  if (!row) return 'Gift tracking'
  return primaryName.value
    ? `Gift tracking — #${row.family_id} ${primaryName.value}`
    : `Gift tracking — family #${row.family_id}`
})

/** Editable state as a stable string for dirty comparison. */
function currentSnapshot(): string {
  return JSON.stringify({
    id_confirmation: idConfirmation.value,
    pickup_date: pickupDate.value,
    pickup_time: pickupTime.value,
    children: children.value,
    new_calls: stagedCalls.value,
  })
}

const dirty = computed(
  () => family.value !== null && currentSnapshot() !== loadedSnapshot.value,
)
useDirtyGuard(dirty)

function nowParts(): { date: string; time: string } {
  const now = new Date()
  const pad = (value: number): string => String(value).padStart(2, '0')
  return {
    date: `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`,
    time: `${pad(now.getHours())}:${pad(now.getMinutes())}`,
  }
}

function setPickupNow(): void {
  const { date, time } = nowParts()
  pickupDate.value = date
  pickupTime.value = time
}

function setChildNow(index: number, kind: 'dropped_off' | 'ready'): void {
  const child = children.value[index]
  if (!child) return
  const { date, time } = nowParts()
  if (kind === 'dropped_off') {
    child.dropped_off_date = date
    child.dropped_off_time = time
  } else {
    child.ready_date = date
    child.ready_time = time
  }
}

function setCallNow(): void {
  const { date, time } = nowParts()
  newCallDate.value = date
  newCallTime.value = time
}

/** A time needs its date; clearing the date clears the time too. */
function onPickupDateChange(): void {
  if (!pickupDate.value) pickupTime.value = ''
}

function onChildDateChange(index: number, kind: 'dropped_off' | 'ready'): void {
  const child = children.value[index]
  if (!child) return
  if (kind === 'dropped_off') {
    if (!child.dropped_off_date) child.dropped_off_time = ''
  } else if (!child.ready_date) {
    child.ready_time = ''
  }
}

function onNewCallDateChange(): void {
  if (!newCallDate.value) newCallTime.value = ''
}

function apply(detail: GiftTrackingDetail): void {
  family.value = detail.family
  version.value = detail.family.row_version
  idConfirmation.value = detail.family.id_confirmation
  pickupDate.value = detail.family.pickup_date ?? ''
  pickupTime.value = detail.family.pickup_time ?? ''
  children.value = (detail.children ?? []).map((child) => ({
    zite_record_id: child.zite_record_id,
    first_name: child.first_name ?? '',
    dob: child.dob ?? null,
    age_at_xmas: child.age_at_xmas ?? null,
    assigned_sponsor_id: child.assigned_sponsor_id ?? null,
    assigned_sponsor_name: child.assigned_sponsor_name ?? null,
    dropped_off_date: child.dropped_off_date ?? '',
    dropped_off_time: child.dropped_off_time ?? '',
    ready_date: child.ready_date ?? '',
    ready_time: child.ready_time ?? '',
  }))
  stagedCalls.value = []
  newCallDate.value = ''
  newCallTime.value = ''
  loadedSnapshot.value = currentSnapshot()
}

async function load(): Promise<void> {
  const season = seasonName.value
  if (!season || props.familyId === null) return
  loading.value = true
  error.value = null
  saveError.value = null
  conflict.value = null
  notice.value = null
  try {
    apply(await getGiftTracking(season, props.familyId))
  } catch (failure) {
    error.value =
      failure instanceof Error ? failure.message : 'detail request failed'
  } finally {
    loading.value = false
  }
}

/** PATCH family fields, all children and the staged calls. */
async function save(): Promise<boolean> {
  const season = seasonName.value
  if (!canEdit.value || !season || props.familyId === null || !family.value)
    return false
  saving.value = true
  saveError.value = null
  conflict.value = null
  notice.value = null
  try {
    const payload: GiftTrackingPatch = {
      id_confirmation: idConfirmation.value,
      pickup_date: pickupDate.value || null,
      pickup_time: pickupTime.value || null,
      children: children.value.map((child) => ({
        zite_record_id: child.zite_record_id,
        dropped_off_date: child.dropped_off_date || null,
        dropped_off_time: child.dropped_off_time || null,
        ready_date: child.ready_date || null,
        ready_time: child.ready_time || null,
      })),
      new_calls: stagedCalls.value.map((call) => ({
        contact: call.contact,
        date: call.date,
        time: call.time || null,
      })),
    }
    const detail = await patchGiftTracking(
      season,
      props.familyId,
      payload,
      version.value,
    )
    apply(detail)
    notice.value = 'Saved.'
    emit('saved')
    return true
  } catch (failure) {
    if (failure instanceof ApiError && failure.status === 412) {
      conflict.value =
        'This family changed elsewhere since it was loaded. Reload to see the latest values, then reapply your edits.'
    } else {
      saveError.value =
        failure instanceof Error ? failure.message : 'Save failed.'
    }
    return false
  } finally {
    saving.value = false
  }
}

function addCall(): void {
  if (!canEdit.value || !newCallDate.value) return
  stagedCalls.value.push({
    contact: newCallContact.value,
    date: newCallDate.value,
    time: newCallTime.value,
  })
  newCallDate.value = ''
  newCallTime.value = ''
}

function removeCall(index: number): void {
  stagedCalls.value.splice(index, 1)
}

function requestClose(): void {
  if (saving.value) return
  if (dirty.value) {
    closeConfirm.value = true
    return
  }
  closeNow()
}

function closeNow(): void {
  closeConfirm.value = false
  closeChecks()
  emit('close')
}

async function saveAndClose(): Promise<void> {
  closeConfirm.value = false
  if (await save()) closeNow()
}

function discardAndClose(): void {
  closeConfirm.value = false
  closeNow()
}

function openChecks(): void {
  checksKey.value = String(family.value?.family_id ?? '')
  checksOpen.value = true
}

function closeChecks(): void {
  checksOpen.value = false
}

/** Stored contact token -> the person it names, falling back to the token. */
function contactLabel(contact: string): string {
  if (contact === 'primary') return primaryName.value || contact
  if (contact === 'secondary') return secondaryName.value || contact
  return contact
}

function formatCall(call: { contact: string; date: string; time?: string | null }): string {
  return [contactLabel(call.contact), call.date, call.time]
    .filter(Boolean)
    .join(' ')
}

/** Esc closes (guarding dirty state); Tab stays inside the dialog. */
function onKeydown(event: KeyboardEvent): void {
  if ((event.target as HTMLElement).closest('.dialog') !== dialog.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    requestClose()
    return
  }
  if (event.key !== 'Tab' || !dialog.value) return
  const focusable = dialog.value.querySelectorAll<HTMLElement>(
    'button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])',
  )
  if (focusable.length === 0) return
  const first = focusable[0]!
  const last = focusable[focusable.length - 1]!
  const active = document.activeElement
  if (event.shiftKey && (active === first || active === dialog.value)) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && active === last) {
    event.preventDefault()
    first.focus()
  }
}

watch(
  () => [props.open, props.familyId] as const,
  async (value, oldValue) => {
    const [open, id] = value
    const wasOpen = oldValue?.[0] ?? false
    if (open && id !== null) {
      if (!wasOpen) opener = document.activeElement as HTMLElement | null
      await load()
      await nextTick()
      dialog.value?.focus()
    } else if (!open && wasOpen) {
      closeConfirm.value = false
      closeChecks()
      family.value = null
      opener?.focus()
      opener = null
    }
  },
  { immediate: true },
)
</script>

<template>
  <div v-if="open" class="dialog-backdrop" @click.self="requestClose">
    <div
      ref="dialog"
      class="dialog gift-modal"
      role="dialog"
      aria-modal="true"
      tabindex="-1"
      :aria-label="title"
      data-testid="gift-modal"
      @keydown="onKeydown"
    >
      <div class="status-line" style="justify-content: space-between">
        <h2 style="margin: 0">{{ title }}</h2>
        <button type="button" :disabled="saving" @click="requestClose">
          Close
        </button>
      </div>

      <p
        v-if="!canEdit"
        class="banner banner-error"
        role="note"
        data-testid="gift-readonly"
      >
        Read-only: contact an admin to request the coordinator role to edit
        gift tracking.
      </p>

      <p v-if="loading" role="status">Loading gift tracking…</p>
      <p
        v-else-if="error && !family"
        class="error-text"
        role="alert"
        data-testid="gift-modal-error"
      >
        {{ error }}
        <button type="button" @click="load">Retry</button>
      </p>

      <template v-else-if="family">
        <div class="status-line" style="margin: 0.5rem 0">
          <span class="muted">Family #{{ family.family_id }}</span>
          <span v-if="family.pickup_location" class="badge">
            {{ family.pickup_location }}
          </span>
        </div>

        <div class="gift-contacts" data-testid="gift-contact-badges">
          <div data-testid="gift-contact-primary">
            <span class="gift-label">Primary contact</span>
            <div class="status-line">
              <strong>{{ primaryName || 'Name not recorded' }}</strong>
              <span>{{ family.primary_email || 'no email' }}</span>
              <button
                v-if="family.primary_email"
                type="button"
                class="badge"
                :class="checkClass(family.email_status)"
                @click="openChecks"
              >
                email: {{ checkLabel(family.email_status) }}
              </button>
              <span>{{ family.primary_phone || 'no phone' }}</span>
              <button
                v-if="family.primary_phone"
                type="button"
                class="badge"
                :class="checkClass(family.phone_status)"
                @click="openChecks"
              >
                phone: {{ checkLabel(family.phone_status) }}
              </button>
            </div>
          </div>

          <div v-if="hasSecondary" data-testid="gift-contact-secondary">
            <span class="gift-label">Secondary contact</span>
            <div class="status-line">
              <strong>{{ secondaryName || 'Name not recorded' }}</strong>
              <template v-if="family.secondary_email">
                <span>{{ family.secondary_email }}</span>
                <button
                  type="button"
                  class="badge"
                  :class="checkClass(family.secondary_email_status)"
                  @click="openChecks"
                >
                  email 2: {{ checkLabel(family.secondary_email_status) }}
                </button>
              </template>
              <template v-if="family.secondary_phone">
                <span>{{ family.secondary_phone }}</span>
                <button
                  type="button"
                  class="badge"
                  :class="checkClass(family.phone_secondary_status)"
                  @click="openChecks"
                >
                  phone 2: {{ checkLabel(family.phone_secondary_status) }}
                </button>
              </template>
              <span
                v-if="!family.secondary_email && !family.secondary_phone"
                class="muted"
              >
                no email or phone
              </span>
            </div>
          </div>
        </div>

        <p
          v-if="conflict"
          class="error-text"
          role="alert"
          data-testid="gift-conflict"
        >
          {{ conflict }}
          <button type="button" :disabled="saving" @click="load">Reload</button>
        </p>
        <p v-if="saveError" class="error-text" role="alert">
          {{ saveError }}
        </p>
        <p v-if="notice" class="notice" role="status">{{ notice }}</p>

        <section class="card" style="margin-top: 0.75rem">
          <h3 style="margin-top: 0">Family pickup</h3>
          <div class="filters" style="margin-bottom: 0">
            <label class="muted">
              pickup date
              <input
                v-model="pickupDate"
                type="date"
                name="pickup_date"
                :disabled="!canEdit"
                data-testid="gift-pickup-date"
                @change="onPickupDateChange"
              />
            </label>
            <label class="muted">
              time
              <input
                v-model="pickupTime"
                type="time"
                name="pickup_time"
                :disabled="!canEdit || !pickupDate"
              />
            </label>
            <button type="button" :disabled="!canEdit" @click="setPickupNow">
              Now
            </button>
            <label class="status-line">
              <input
                v-model="idConfirmation"
                type="checkbox"
                name="id_confirmation"
                :disabled="!canEdit"
                data-testid="gift-id-confirmation"
              />
              ID confirmed
            </label>
          </div>
        </section>

        <section style="margin-top: 0.75rem">
          <h3>Children</h3>
          <p v-if="children.length === 0" class="muted">
            No children in this family.
          </p>
          <table v-else class="data editor-table gift-children">
            <thead>
              <tr>
                <th>Child</th>
                <th>DOB</th>
                <th>Age at Christmas</th>
                <th>Sponsor</th>
                <th>Dropped off</th>
                <th>Ready</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="(child, index) in children"
                :key="child.zite_record_id"
              >
                <td>{{ child.first_name }}</td>
                <td>{{ child.dob || '—' }}</td>
                <td>{{ child.age_at_xmas ?? '—' }}</td>
                <td>
                  <RouterLink
                    v-if="child.assigned_sponsor_id !== null"
                    :to="`/registry/sponsors/${child.assigned_sponsor_id}`"
                  >
                    {{
                      child.assigned_sponsor_name ||
                      `Sponsor ${child.assigned_sponsor_id}`
                    }}
                  </RouterLink>
                  <span v-else class="muted">unassigned</span>
                </td>
                <td>
                  <div class="date-group">
                    <input
                      v-model="child.dropped_off_date"
                      type="date"
                      :disabled="!canEdit"
                      :aria-label="`${child.first_name} dropped off date`"
                      @change="onChildDateChange(index, 'dropped_off')"
                    />
                    <input
                      v-model="child.dropped_off_time"
                      type="time"
                      :disabled="!canEdit || !child.dropped_off_date"
                      :aria-label="`${child.first_name} dropped off time`"
                    />
                    <button
                      type="button"
                      :disabled="!canEdit"
                      @click="setChildNow(index, 'dropped_off')"
                    >
                      Now
                    </button>
                  </div>
                </td>
                <td>
                  <div class="date-group">
                    <input
                      v-model="child.ready_date"
                      type="date"
                      :disabled="!canEdit"
                      :aria-label="`${child.first_name} ready date`"
                      @change="onChildDateChange(index, 'ready')"
                    />
                    <input
                      v-model="child.ready_time"
                      type="time"
                      :disabled="!canEdit || !child.ready_date"
                      :aria-label="`${child.first_name} ready time`"
                    />
                    <button
                      type="button"
                      :disabled="!canEdit"
                      @click="setChildNow(index, 'ready')"
                    >
                      Now
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </section>

        <section class="card" style="margin-top: 0.75rem">
          <h3 style="margin-top: 0">Call log</h3>
          <p v-if="!(family.calls ?? []).length" class="muted">
            No calls recorded.
          </p>
          <ul v-else style="margin: 0 0 0.5rem; padding-left: 1.1rem">
            <li v-for="call in family.calls ?? []" :key="call.id">
              {{ formatCall(call) }}
              <span class="muted">
                · {{ call.created_by }} · {{ formatTime(call.created_at) }}
              </span>
            </li>
          </ul>

          <div v-if="stagedCalls.length" data-testid="gift-staged-calls">
            <h4 style="margin: 0.5rem 0 0.25rem">Unsaved calls</h4>
            <ul style="margin: 0; padding-left: 1.1rem">
              <li v-for="(call, index) in stagedCalls" :key="index">
                {{ formatCall(call) }}
                <span class="badge check-warn">unsaved</span>
                <button type="button" @click="removeCall(index)">Remove</button>
              </li>
            </ul>
          </div>

          <div v-if="canEdit" class="filters" style="margin-top: 0.5rem">
            <label class="muted">
              contact
              <select v-model="newCallContact">
                <option value="primary">
                  Primary — {{ primaryName || 'primary' }}
                </option>
                <option value="secondary">
                  Secondary — {{ secondaryName || 'secondary' }}
                </option>
              </select>
            </label>
            <label class="muted">
              date
              <input
                v-model="newCallDate"
                type="date"
                name="new_call_date"
                @change="onNewCallDateChange"
              />
            </label>
            <label class="muted">
              time (optional)
              <input
                v-model="newCallTime"
                type="time"
                name="new_call_time"
                :disabled="!canEdit || !newCallDate"
              />
            </label>
            <button type="button" @click="setCallNow">Now</button>
            <button
              type="button"
              :disabled="!newCallDate"
              data-testid="gift-add-call"
              @click="addCall"
            >
              Add call
            </button>
          </div>
        </section>

        <div class="dialog-actions">
          <button
            v-if="canEdit"
            type="button"
            class="primary"
            data-testid="gift-save"
            :disabled="saving || !dirty"
            @click="save"
          >
            {{ saving ? 'Saving…' : 'Save' }}
          </button>
          <button type="button" :disabled="saving" @click="requestClose">
            {{ canEdit ? 'Cancel' : 'Close' }}
          </button>
        </div>

        <ConfirmDialog
          :open="closeConfirm"
          title="Unsaved changes"
          message="This family has unsaved gift tracking changes."
          confirm-label="Save"
          alternate-label="Discard"
          @confirm="saveAndClose"
          @alternate="discardAndClose"
          @cancel="closeConfirm = false"
        />
      </template>

      <CheckInfoPopup
        :open="checksOpen"
        entity="family"
        :entity-key="checksKey"
        @close="closeChecks"
      />
    </div>
  </div>
</template>

<style scoped>
.gift-modal {
  width: min(80rem, 96vw);
  max-width: none;
  max-height: 92vh;
  overflow-y: auto;
  outline: none;
}

.gift-children {
  min-width: 52rem;
}

/* Two labelled people, not one flat run of email/phone pairs. */
.gift-contacts {
  display: grid;
  gap: 0.6rem;
  margin-bottom: 0.5rem;
}

.gift-label {
  display: block;
  font-size: 0.7rem;
  text-transform: uppercase;
  letter-spacing: 0.03em;
  color: var(--muted);
}

.date-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.3rem;
}

.gift-children .date-group input[type='date'] {
  width: 9.5rem;
}

.gift-children .date-group input[type='time'] {
  width: 7.5rem;
  font: inherit;
  padding: 0.35rem 0.5rem;
  border: 1px solid var(--border-strong);
  border-radius: 4px;
  background: var(--surface);
}
</style>
