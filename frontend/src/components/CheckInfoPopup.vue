<script setup lang="ts">
/** One entity's check-API info behind its validation badges. */

import { nextTick, ref, watch } from 'vue'

import { getEntityChecks, type CheckRow } from '../api/audit'
import { useSessionStore } from '../stores/session'

const props = defineProps<{
  open: boolean
  entity: 'family' | 'sponsor'
  entityKey: string
}>()

const emit = defineEmits<{ close: [] }>()

const SECTIONS = [
  { name: 'email', label: 'Email (ZeroBounce)' },
  { name: 'address', label: 'Address (Nominatim)' },
  { name: 'phone', label: 'Phone (Twilio)' },
] as const

const loading = ref(false)
const error = ref('')
const sections = ref<Record<string, CheckRow[]>>({})
const dialog = ref<HTMLDivElement | null>(null)
const closeButton = ref<HTMLButtonElement | null>(null)
let opener: HTMLElement | null = null

/** Display fields per section, in order; the payload stays separate. */
const fieldOrder: Record<string, string[]> = {
  email: ['email', 'field', 'status', 'sub_status', 'did_you_mean', 'checked_at'],
  address: ['query', 'status', 'display_name', 'lat', 'lon', 'checked_at'],
  phone: [
    'phone',
    'field',
    'status',
    'validation_errors',
    'line_type',
    'caller_name',
    'line_status',
    'checked_at',
  ],
}

/** One check row as label/value lines. */
function fields(section: string, row: CheckRow): [string, string][] {
  return fieldOrder[section]!
    .filter(
      (name) =>
        row[name] !== undefined && row[name] !== null && row[name] !== '',
    )
    .map((name) => [name.replaceAll('_', ' '), String(row[name])])
}

/** Pretty-printed provider payload for one row (empty when withheld). */
function payload(row: CheckRow): string {
  const raw = row.response_json
  if (typeof raw !== 'string' || !raw) return ''
  try {
    return JSON.stringify(JSON.parse(raw), null, 2)
  } catch {
    return raw
  }
}

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    sections.value = await getEntityChecks(
      useSessionStore().season?.name ?? '',
      props.entity,
      props.entityKey,
    )
  } catch (failure) {
    error.value =
      failure instanceof Error ? failure.message : 'request failed'
  } finally {
    loading.value = false
  }
}

watch(
  () => props.open,
  async (open, wasOpen) => {
    if (open) {
      void load()
      await nextTick()
      closeButton.value?.focus()
    } else if (wasOpen) {
      opener?.focus()
      opener = null
    }
  },
  { immediate: true },
)

/** Esc closes; Tab stays inside the dialog (focus trap). */
function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.preventDefault()
    emit('close')
    return
  }
  if (event.key !== 'Tab' || !dialog.value) return
  const focusable = dialog.value.querySelectorAll<HTMLElement>(
    'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
  )
  if (focusable.length === 0) return
  const first = focusable[0]!
  const last = focusable[focusable.length - 1]!
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}
</script>

<template>
  <div v-if="open" class="dialog-backdrop" @click.self="emit('close')">
    <div
      ref="dialog"
      class="dialog"
      role="dialog"
      aria-modal="true"
      aria-label="Validation checks"
      data-testid="checks-popup"
      @keydown="onKeydown"
    >
      <h2 style="margin-top: 0">Validation checks</h2>
      <p v-if="loading" role="status">Loading checks…</p>
      <p v-else-if="error" class="error-text" role="alert">
        {{ error }} <button type="button" @click="load">Retry</button>
      </p>
      <template v-else>
        <section
          v-for="section in SECTIONS"
          :key="section.name"
          style="margin-bottom: 0.75rem"
        >
          <h3 style="margin: 0 0 0.25rem">{{ section.label }}</h3>
          <p
            v-if="!(sections[section.name] ?? []).length"
            class="muted"
            style="margin: 0"
          >
            No checks recorded for this row's values.
          </p>
          <div
            v-for="(row, index) in sections[section.name] ?? []"
            :key="index"
            class="card"
            style="padding: 0.5rem; margin: 0.25rem 0"
          >
            <div v-for="[label, value] in fields(section.name, row)" :key="label">
              <strong>{{ label }}:</strong> {{ value }}
            </div>
            <details v-if="payload(row)" style="margin-top: 0.25rem">
              <summary>Provider response</summary>
              <pre style="white-space: pre-wrap; font-size: 0.8rem">{{
                payload(row)
              }}</pre>
            </details>
          </div>
        </section>
      </template>
      <div class="dialog-actions">
        <button
          ref="closeButton"
          type="button"
          data-testid="checks-close"
          @click="emit('close')"
        >
          Close
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
pre {
  max-height: 16rem;
  overflow: auto;
}
</style>
