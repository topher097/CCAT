<script setup lang="ts">
/** /dispatch: generate packets, then review and send sponsor email. */

import { computed, onMounted, onUnmounted, ref } from 'vue'
import { RouterLink, useRoute } from 'vue-router'

import {
  draftDispatchEmails,
  getDispatchDraft,
  listDispatch,
  listDispatchChildren,
  patchDispatchDraft,
  sendDispatchEmail,
  type DispatchChild,
  type DispatchDraft,
  type DispatchDraftRequest,
  type DispatchListView,
  type DispatchRow,
} from '../api/dispatch'
import { artifactDownloadUrl } from '../api/commands'
import { ApiError } from '../api/client'
import { dispatchPackets, undispatchPackets } from '../api/manual-match'
import {
  enqueueJob,
  isActive,
  listJobs,
  progressOf,
  type Job,
} from '../api/jobs'
import ConfirmDialog from '../components/ConfirmDialog.vue'
import DispatchGenerationBar from '../components/DispatchGenerationBar.vue'
import DispatchSponsorTable from '../components/DispatchSponsorTable.vue'
import PopupFrame from '../components/PopupFrame.vue'
import SponsorEmailModal from '../components/SponsorEmailModal.vue'
import { useSessionStore } from '../stores/session'
import { personName } from '../utils/sponsor'
import { useJobPopup } from '../composables/useJobPopup'

const UNKNOWN_SEND_MESSAGE =
  'We do not know whether this email was accepted. Check the sent mail before sending again.'

const session = useSessionStore()
const route = useRoute()
const { openJob } = useJobPopup()
const seasonName = computed(() => session.season?.name ?? '')
const focusSponsorId = computed(() => {
  const query = route.query.sponsor
  const value = Array.isArray(query) ? query[0] : query
  if (typeof value !== 'string' || !/^[1-9]\d*$/.test(value)) return null
  const id = Number(value)
  return Number.isSafeInteger(id) ? id : null
})
const data = ref<DispatchListView | null>(null)
const children = ref<DispatchChild[]>([])
const loading = ref(false)
const error = ref<string | null>(null)
const notice = ref<string | null>(null)
const dispatchActionError = ref<string | null>(null)
const undispatchOpen = ref(false)
const undispatchRow = ref<DispatchRow | null>(null)
const undispatchMessage = computed(() => {
  const row = undispatchRow.value
  const name = row ? personName(row) : 'This sponsor'
  return (
    `${name} was already dispatched: the packet email has gone out.` +
    ` Undo the dispatch only to change assignments or the packet; the packet` +
    ` must be re-sent after any changes.`
  )
})
const activeJob = ref<Job | null>(null)
const generationBar = ref<InstanceType<typeof DispatchGenerationBar> | null>(null)
const enqueueing = ref(false)
const generationError = ref<string | null>(null)
const conflictJobId = ref<number | null>(null)

const emailOpen = ref(false)
const selectedRow = ref<DispatchRow | null>(null)
const packetRow = ref<DispatchRow | null>(null)
const packetTitle = computed(() =>
  packetRow.value
    ? `Sponsor #${packetRow.value.sponsor_id} packet — ${personName(packetRow.value)}`
    : '',
)
const packetSrc = computed(() =>
  packetRow.value?.packet_pdf_artifact_id != null
    ? `${artifactDownloadUrl(packetRow.value.packet_pdf_artifact_id)}?inline=true`
    : '',
)
const draft = ref<DispatchDraft | null>(null)
const draftLoading = ref(false)
const draftError = ref<string | null>(null)
const saving = ref(false)
const sending = ref(false)
const regenerating = ref(false)
const sendState = ref<'failed' | 'unknown' | null>(null)
const sendError = ref<string | null>(null)
// A physical-packet sponsor normally gets no email, so the send is
// confirmed before the draft is opened.
const physicalPacketOpen = ref(false)
const physicalPacketRow = ref<DispatchRow | null>(null)
const physicalPacketMessage = computed(() => {
  const row = physicalPacketRow.value
  const name = row ? personName(row) : 'This sponsor'
  return (
    `${name} is flagged for a physical packet. Sponsors with a physical` +
    ` packet normally get no email. Continue only if this sponsor should` +
    ` also receive the packet by email. The draft opens next; the email` +
    ` goes out only when you press Send email.`
  )
})
let draftRequest = 0
let pollTimer: number | undefined

const canSend = computed(
  () => Boolean(data.value?.can_send && session.hasRole('admin')),
)
// Marking a sponsor dispatched writes to the sponsor row, so it needs the
// coordinator role the manual-match dispatch endpoint requires.
const canMarkDispatched = computed(() =>
  session.hasRole('coordinator', 'admin'),
)
// Packet generation enqueues a generate job, which the API restricts to
// coordinators and admins.
const canGenerate = computed(() => session.hasRole('coordinator', 'admin'))
// Rescinding dispatch is a correction action, admin-only like duplication
// unaudit.
const canUndispatch = computed(() => session.hasRole('admin'))
const jobProgress = computed(() =>
  activeJob.value ? progressOf(activeJob.value) : null,
)

function failureMessage(failure: unknown, fallback: string): string {
  return failure instanceof Error ? failure.message : fallback
}

async function load(): Promise<void> {
  if (!seasonName.value) {
    data.value = null
    return
  }
  loading.value = true
  error.value = null
  try {
    data.value = await listDispatch(seasonName.value)
  } catch (failure) {
    error.value = failureMessage(failure, 'Dispatch request failed.')
  } finally {
    loading.value = false
  }
}

async function loadChildren(): Promise<void> {
  if (!seasonName.value) return
  try {
    children.value = (await listDispatchChildren(seasonName.value)).rows
  } catch {
    children.value = []
  }
}

async function pollJobs(): Promise<void> {
  if (pollTimer !== undefined) window.clearTimeout(pollTimer)
  pollTimer = undefined
  if (!seasonName.value) {
    activeJob.value = null
    return
  }
  try {
    const jobs = await listJobs(seasonName.value)
    activeJob.value =
      jobs.find((job) => job.job_type === 'generate' && isActive(job)) ?? null
  } catch {
    activeJob.value = null
  }
  if (activeJob.value) {
    pollTimer = window.setTimeout(() => void pollJobs(), 3000)
  }
}

function refresh(): void {
  void load()
  void loadChildren()
  void pollJobs()
}

function fieldErrors(context: Record<string, unknown>): string {
  const errors = context.errors
  if (!Array.isArray(errors)) return ''
  return errors
    .map((entry) => {
      const item = entry as { loc?: unknown; msg?: unknown }
      const loc = Array.isArray(item.loc) ? item.loc.join('.') : ''
      return [loc, String(item.msg ?? '')].filter(Boolean).join(': ')
    })
    .join('; ')
}

async function enqueueGenerate(options: Record<string, unknown>): Promise<void> {
  const season = seasonName.value
  if (!season) {
    generationError.value = 'No active season loaded.'
    return
  }
  enqueueing.value = true
  generationError.value = null
  conflictJobId.value = null
  try {
    const job = await enqueueJob(season, 'generate', options)
    activeJob.value = job
    openJob(job.id)
  } catch (failure) {
    if (!(failure instanceof ApiError)) {
      generationError.value = 'Enqueue failed.'
      return
    }
    const details = fieldErrors(failure.context)
    generationError.value = details
      ? `${failure.message}: ${details}`
      : failure.message
    if (failure.status === 409) {
      const match = /#(\d+)/.exec(failure.message)
      conflictJobId.value = match ? Number(match[1]) : null
    }
  } finally {
    enqueueing.value = false
  }
}

function generatePacket(sponsorId: number, overwrite: boolean): void {
  generationBar.value?.requestSponsor(sponsorId, overwrite)
}

async function markDispatched(row: DispatchRow): Promise<void> {
  const season = seasonName.value
  if (!season) return
  dispatchActionError.value = null
  notice.value = null
  try {
    await dispatchPackets(season, {
      sponsor_id: row.sponsor_id,
      expected_versions: {
        [`sponsor:${row.sponsor_id}`]: row.sponsor_row_version,
      },
    })
    await load()
    notice.value = `Sponsor #${row.sponsor_id} marked dispatched.`
  } catch (failure) {
    dispatchActionError.value = failureMessage(
      failure,
      'Could not mark sponsor dispatched.',
    )
  }
}

async function undispatch(row: DispatchRow): Promise<void> {
  const season = seasonName.value
  if (!season) return
  dispatchActionError.value = null
  notice.value = null
  try {
    await undispatchPackets(season, {
      sponsor_id: row.sponsor_id,
      expected_versions: {
        [`sponsor:${row.sponsor_id}`]: row.sponsor_row_version,
      },
    })
    await load()
    notice.value = `Sponsor #${row.sponsor_id} dispatch rescinded. Re-send the packet after changes.`
  } catch (failure) {
    dispatchActionError.value = failureMessage(
      failure,
      'Could not undo the dispatch.',
    )
  }
}

function openUndispatch(row: DispatchRow): void {
  undispatchRow.value = row
  undispatchOpen.value = true
}

function confirmUndispatch(): void {
  const row = undispatchRow.value
  undispatchOpen.value = false
  undispatchRow.value = null
  if (row) void undispatch(row)
}

function cancelUndispatch(): void {
  undispatchOpen.value = false
  undispatchRow.value = null
}

function openPacket(row: DispatchRow): void {
  packetRow.value = row
}

function patchRow(sponsorId: number, patch: Partial<DispatchRow>): void {
  if (data.value) {
    data.value = {
      ...data.value,
      rows: data.value.rows.map((row) =>
        row.sponsor_id === sponsorId ? { ...row, ...patch } : row,
      ),
    }
  }
  if (selectedRow.value?.sponsor_id === sponsorId) {
    selectedRow.value = { ...selectedRow.value, ...patch }
  }
}

async function openEmail(row: DispatchRow): Promise<void> {
  // A sent sponsor is read-only in the pop-up, so only the path that can
  // reach a send needs the physical-packet confirmation.
  if (row.physical_packet && row.email_status !== 'sent') {
    physicalPacketRow.value = row
    physicalPacketOpen.value = true
    return
  }
  await loadEmail(row)
}

function confirmPhysicalPacket(): void {
  const row = physicalPacketRow.value
  physicalPacketOpen.value = false
  physicalPacketRow.value = null
  if (row) void loadEmail(row)
}

function cancelPhysicalPacket(): void {
  physicalPacketOpen.value = false
  physicalPacketRow.value = null
}

async function loadEmail(row: DispatchRow): Promise<void> {
  const season = seasonName.value
  if (!season) return
  const request = ++draftRequest
  selectedRow.value = row
  draft.value = null
  draftError.value = null
  sendState.value = null
  sendError.value = null
  notice.value = null
  emailOpen.value = true
  draftLoading.value = true
  try {
    if (row.email_status === 'not_drafted') {
      const refreshed = await draftDispatchEmails(season, {
        sponsor_ids: [row.sponsor_id],
        all: false,
        overwrite: false,
      })
      if (request !== draftRequest) return
      data.value = refreshed
    }
    const loaded = await getDispatchDraft(season, row.sponsor_id)
    if (request === draftRequest) draft.value = loaded
  } catch (failure) {
    if (request === draftRequest) {
      draftError.value = failureMessage(failure, 'Draft request failed.')
    }
  } finally {
    if (request === draftRequest) draftLoading.value = false
  }
}

function closeEmail(): void {
  if (sending.value) return
  ++draftRequest
  emailOpen.value = false
  selectedRow.value = null
  draft.value = null
  draftLoading.value = false
  draftError.value = null
  sendState.value = null
  sendError.value = null
}

async function reloadDraft(): Promise<void> {
  if (selectedRow.value) await openEmail(selectedRow.value)
}

async function regenerateDraft(): Promise<void> {
  const season = seasonName.value
  const row = selectedRow.value
  if (!season || !row || sending.value || regenerating.value) return
  if (row.packets_dispatched || row.email_status === 'sent') return
  const request = ++draftRequest
  regenerating.value = true
  draftError.value = null
  try {
    const refreshed = await draftDispatchEmails(season, {
      sponsor_ids: [row.sponsor_id],
      all: false,
      overwrite: true,
    })
    if (request !== draftRequest) return
    data.value = refreshed
    const updated = await getDispatchDraft(season, row.sponsor_id)
    if (request !== draftRequest) return
    draft.value = updated
    const refreshedRow = refreshed.rows.find(
      (item) => item.sponsor_id === row.sponsor_id,
    )
    patchRow(row.sponsor_id, {
      draft_version: updated.version,
      draft_subject: updated.subject,
      email_status: refreshedRow?.email_status ?? 'draft_edited',
      email_error: null,
    })
  } catch (failure) {
    if (request === draftRequest) {
      draftError.value = failureMessage(
        failure,
        'Could not regenerate the draft.',
      )
    }
  } finally {
    regenerating.value = false
  }
}

async function saveDraft(edit: DispatchDraftRequest): Promise<void> {
  const season = seasonName.value
  const current = draft.value
  const row = selectedRow.value
  if (!season || !current || !row || sending.value) return
  saving.value = true
  draftError.value = null
  try {
    const updated = await patchDispatchDraft(
      season,
      row.sponsor_id,
      edit,
      current.version,
    )
    draft.value = updated
    patchRow(row.sponsor_id, {
      draft_version: updated.version,
      draft_subject: updated.subject,
      email_status: 'draft_edited',
      email_error: null,
    })
  } catch (failure) {
    draftError.value = failureMessage(failure, 'Could not save the draft.')
  } finally {
    saving.value = false
  }
}

async function sendEmail(edit: DispatchDraftRequest): Promise<void> {
  const season = seasonName.value
  const current = draft.value
  const row = selectedRow.value
  if (!season || !current || !row || sending.value) return
  sending.value = true
  sendState.value = null
  sendError.value = null
  draftError.value = null
  try {
    const result = await sendDispatchEmail(season, row.sponsor_id, {
      version: current.version,
      subject: edit.subject,
      note: edit.note,
    })
    const editSubject = edit.subject ?? current.subject
    const editNote = edit.note ?? current.note
    if (result.state === 'sent') {
      const recipient = current.to_email || row.email || 'no address'
      notice.value = `Sent packet email to ${personName(row)} (${recipient}). Sponsor #${row.sponsor_id} is now marked dispatched.`
      patchRow(row.sponsor_id, {
        email_status: 'sent',
        email_sent_at: result.sent_at,
        email_error: null,
        draft_version: result.draft_version,
        packets_dispatched: true,
        packets_dispatched_at: result.sent_at,
      })
      sending.value = false
      closeEmail()
      return
    }

    sendState.value = result.state === 'unknown' ? 'unknown' : 'failed'
    sendError.value =
      sendState.value === 'unknown'
        ? UNKNOWN_SEND_MESSAGE
        : result.error || 'The packet email was refused.'
    draft.value = {
      ...current,
      version: result.draft_version,
      subject: editSubject,
      note: editNote,
      email_status: sendState.value === 'unknown' ? 'unknown' : 'failed',
      email_error: result.error,
    }
    patchRow(row.sponsor_id, {
      email_status: sendState.value === 'unknown' ? 'unknown' : 'failed',
      email_error: result.error,
      draft_version: result.draft_version,
    })
  } catch (failure) {
    const uncertain = failure instanceof ApiError && failure.status === 0
    sendState.value = uncertain ? 'unknown' : 'failed'
    sendError.value = uncertain
      ? UNKNOWN_SEND_MESSAGE
      : failureMessage(failure, 'The packet email could not be sent.')
  } finally {
    sending.value = false
  }
}

onMounted(refresh)
onUnmounted(() => {
  ++draftRequest
  if (pollTimer !== undefined) window.clearTimeout(pollTimer)
})
</script>

<template>
  <section>
    <div class="status-line" style="justify-content: space-between">
      <h1 style="margin: 0">Dispatch</h1>
      <button type="button" :disabled="loading" @click="refresh">Refresh</button>
    </div>
    <p class="muted">
      Generate child info sheets and sponsor packets, then review and send each sponsor's packet email.
      <RouterLink to="/jobs">Job center</RouterLink>
    </p>

    <div v-if="activeJob" class="card status-line" data-testid="active-generation-job">
      <strong>Generate job #{{ activeJob.id }}</strong>
      <span>{{ jobProgress?.phase || activeJob.status }}</span>
      <span>
        {{ jobProgress?.completed ?? 0 }} / {{ jobProgress?.total ?? '—' }}
      </span>
      <button type="button" @click="openJob(activeJob.id)">Open job</button>
    </div>

    <p v-if="notice" class="notice" role="status" data-testid="send-notice">
      {{ notice }}
    </p>
    <p
      v-if="dispatchActionError"
      class="error-text"
      role="alert"
      data-testid="dispatch-action-error"
    >
      {{ dispatchActionError }}
    </p>

    <p v-if="!seasonName" class="muted">No active season loaded.</p>
    <p v-else-if="loading && !data" role="status">Loading dispatch work list…</p>
    <p v-else-if="error" class="error-text" role="alert" data-testid="dispatch-error">
      {{ error }}
      <button type="button" @click="load">Retry</button>
    </p>

    <template v-else-if="data">
      <DispatchGenerationBar
        v-if="canGenerate"
        ref="generationBar"
        :totals="data.totals"
        :enqueueing="enqueueing"
        :error="generationError"
        :conflict-job-id="conflictJobId"
        @run="enqueueGenerate"
      />

      <p v-if="!data.mail_configured" class="muted" data-testid="mail-not-configured">
        The mail account is not configured. Drafts can be reviewed, but packet email cannot be sent.
      </p>

      <p v-if="data.rows.length === 0" class="card" data-testid="dispatch-empty">
        No sponsor has assigned children yet. Run matching or assign families first.
        <RouterLink to="/match">Open matching</RouterLink>
      </p>
      <DispatchSponsorTable
        v-else
        :rows="data.rows"
        :season="seasonName"
        :focus-sponsor-id="focusSponsorId"
        :children="children"
        :can-send="canSend"
        :can-mark-dispatched="canMarkDispatched"
        :can-undispatch="canUndispatch"
        :can-generate="canGenerate"
        :mail-configured="data.mail_configured"
        style="margin-top: 1rem"
        @open-email="openEmail"
        @generate-packet="generatePacket"
        @view-packet="openPacket"
        @mark-dispatched="markDispatched"
        @undispatch="openUndispatch"
      />
    </template>

    <SponsorEmailModal
      :open="emailOpen"
      :row="selectedRow"
      :draft="draft"
      :loading="draftLoading"
      :error="draftError"
      :saving="saving"
      :sending="sending"
      :regenerating="regenerating"
      :send-state="sendState"
      :send-error="sendError"
      :can-send="canSend"
      @close="closeEmail"
      @reload="reloadDraft"
      @save="saveDraft"
      @send="sendEmail"
      @regenerate="regenerateDraft"
    />
    <PopupFrame
      :open="packetRow !== null"
      :title="packetTitle"
      :src="packetSrc"
      @close="packetRow = null"
    />
    <ConfirmDialog
      :open="undispatchOpen"
      title="Undo dispatch"
      :message="undispatchMessage"
      confirm-label="Undo dispatch"
      dangerous
      @confirm="confirmUndispatch"
      @cancel="cancelUndispatch"
    />
    <ConfirmDialog
      :open="physicalPacketOpen"
      title="Physical packet sponsor"
      :message="physicalPacketMessage"
      confirm-label="Continue to draft"
      @confirm="confirmPhysicalPacket"
      @cancel="cancelPhysicalPacket"
    />
  </section>
</template>
