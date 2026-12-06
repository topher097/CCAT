<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'

import { ApiError } from '../api/client'
import {
  assignDuplicationChildren,
  DUPLICATION_KIND_LABELS,
  auditDuplication,
  undoDuplicationAudit,
  decideDuplication,
  getDuplication,
  type DuplicationDecision,
  type DuplicationDetail,
  type DuplicationMember,
} from '../api/duplications'
import { patchEntity, SEGMENT, type Entity, type EntityPatch } from '../api/audit'
import { useAuditNav } from '../composables/useAuditNav'
import { useSessionStore } from '../stores/session'
import { useDirtyGuard } from '../composables/useDirtyGuard'
import { ENTITY_FIELDS, formatTime } from '../utils/format'
import { differs, normalizeValue, toAge } from '../utils/diff'
import AuditBackLink from '../components/AuditBackLink.vue'
import StatusBadge from '../components/StatusBadge.vue'
import ConfirmDialog from '../components/ConfirmDialog.vue'

const route = useRoute()
const session = useSessionStore()
const detail = ref<DuplicationDetail | null>(null)
const draft = reactive<Record<string, unknown>>({})
const touched = ref<Set<string>>(new Set())
/** The decisions the auditor toggled but has not saved yet. */
const pending = ref<Map<string, DuplicationDecision>>(new Map())
/**
 * The row key the Current column is bound to. It follows the surviving entry
 * while the column is clean, and stays fixed while the column holds edits.
 */
const boundKey = ref<string | null>(null)
/** Whether the column stays on boundKey: an edit or a sponsor pick holds it. */
const pinned = ref(false)
/** Per-child family choice for a split family group. */
const childrenDraft = reactive<Record<string, number | null>>({})
const loading = ref(false)
const saving = ref(false)
const loadError = ref<string | null>(null)
const submitError = ref<string | null>(null)
const notice = ref<string | null>(null)
const stale = ref(false)
const ignoreTarget = ref<DuplicationMember | null>(null)
const releaseTarget = ref<DuplicationMember | null>(null)
const auditConfirm = ref(false)
const blockerOpen = ref(false)

/** Identity fields live in the column header, not in the field rows. */
const IDENTITY_FIELDS = new Set(['zite_record_id', 'zite_created_at', 'created'])
/** Fields the server stores as integers. */
const NUMERIC_FIELDS = new Set(['age_reported', 'num_children'])

const groupId = computed(() => String(route.params.id ?? ''))
const seasonName = computed(() => session.season?.name ?? '')
const isAdmin = computed(() => session.hasRole('admin'))
/** Decisions, current-column saves, child assignment and audit need auditor. */
const canAudit = computed(() => session.hasRole('auditor'))
/** The back button returns to the duplications list this group came from. */
const { listUrl, query: carriedQuery } = useAuditNav('/registry/duplications')
/** The list's filters, carried in the URL, decide the neighbours. */
const filters = computed(() => {
  const params = new URLSearchParams(carriedQuery.value)
  return {
    q: params.get('q') ?? '',
    entity: params.get('entity'),
    kind: params.get('kind'),
  }
})
/** An angel claim conflict: two sponsors claim the same child. */
const isContest = computed(
  () => detail.value?.kind === 'angel_claim_conflict',
)
const members = computed<DuplicationMember[]>(
  () => (detail.value?.members ?? []) as DuplicationMember[],
)
const entity = computed<Entity>(() =>
  detail.value?.entity === 'family' || detail.value?.entity === 'sponsor'
    ? detail.value.entity
    : 'child',
)
const editableFields = computed(() => new Set(ENTITY_FIELDS[entity.value].map((spec) => spec.field)))
const labels = computed<Record<string, string>>(() =>
  Object.fromEntries(
    ENTITY_FIELDS[entity.value].map((spec) => [spec.field, spec.label]),
  ),
)

/** The flagged survivor from the screening run — a suggestion, not the authority. */
const flaggedMember = computed<DuplicationMember | null>(
  () =>
    members.value.find((member) => member.survivor && member.screened) ??
    members.value.find((member) => member.survivor) ??
    null,
)
/** Members with no effective decision are candidates to survive. */
const undecidedMembers = computed<DuplicationMember[]>(() =>
  members.value.filter((member) => effectiveDecisionOf(member) === null),
)
/** The single surviving entry, when the group is resolved. */
const survivingEntry = computed<DuplicationMember | null>(() => {
  if (undecidedMembers.value.length !== 1) return null
  return undecidedMembers.value[0] ?? null
})
/** A recorded state row exists: the group's adjudication is final. The
 *  detail's status is derived from the decisions, so it cannot tell a
 *  pending group with one survivor from a recorded-resolved one;
 *  `audited_at` only exists once the state row is written. */
const adjudicationRecorded = computed(
  () => detail.value?.audited_at != null,
)
/** A multi-member group recorded resolved: the Current column is gone. */
const resolvedAdjudication = computed(
  () =>
    detail.value !== null &&
    members.value.length > 1 &&
    adjudicationRecorded.value &&
    detail.value.status === 'resolved',
)
/** One undecided survivor on a still-pending group: the resolve-only choice. */
const pendingResolution = computed(
  () =>
    detail.value !== null &&
    members.value.length > 1 &&
    !adjudicationRecorded.value &&
    undecidedMembers.value.length === 1,
)
/** The member the Current column would bind to if it were clean. */
const preferredMember = computed<DuplicationMember | null>(
  () =>
    survivingEntry.value ??
    flaggedMember.value ??
    // A manual group has no flagged survivor; bind to a real row while pending.
    // With no undecided member there is no entry to write to, so stay unbound.
    (adjudicationRecorded.value || undecidedMembers.value.length === 0
      ? null
      : (members.value[0] ?? null)),
)
/** The member the Current column is actually bound to. */
const boundMember = computed<DuplicationMember | null>(() => {
  if (pinned.value && boundKey.value) {
    const held = members.value.find((member) => member.row_key === boundKey.value)
    if (held) return held
  }
  return preferredMember.value
})
const isSponsorGroup = computed(() => entity.value === 'sponsor')
/** A member's sponsor number: its own row's sponsor_id, else its row key. */
function sponsorNumberOf(member: DuplicationMember): number | null {
  const id = Number(member.screened?.sponsor_id ?? member.row_key)
  return Number.isNaN(id) ? null : id
}
/** A member whose row is ignored cannot become the group's entry. */
function isIgnored(member: DuplicationMember): boolean {
  return decisionOf(member) === 'ignore' || member.row_status === 'ignored'
}
const hasIgnoredMember = computed(() => members.value.some(isIgnored))
const boundSponsorNumber = computed<number | null>(() =>
  boundMember.value ? sponsorNumberOf(boundMember.value) : null,
)
/** The column is locked to a different row than the current surviving entry. */
const bindingLocked = computed(
  () =>
    boundMember.value !== null &&
    boundMember.value.row_key !== preferredMember.value?.row_key,
)
/** The bound row's stored values, with the group's merged editable fields over them. */
const currentRow = computed<Record<string, unknown> | null>(() => {
  if (!boundMember.value) return null
  return {
    ...(boundMember.value.screened ?? {}),
    ...(detail.value?.current ?? {}),
  }
})
const currentKey = computed<string>(() => boundMember.value?.row_key ?? '')
const currentReadonly = computed(
  () =>
    boundMember.value?.row_status === 'audited' ||
    detail.value?.current_locked === true,
)
/** The group's current column is pinned to a final audited row. */
const currentLocked = computed(
  () => detail.value?.current_locked === true,
)
const isDirty = computed(() => touched.value.size > 0 || pending.value.size > 0)
/** The row can take a column write: it has a version, the group still needs
 *  adjudication, and the row is not audited. */
const columnWritable = computed(
  () =>
    !resolvedAdjudication.value &&
    boundMember.value?.row_version !== null &&
    boundMember.value?.row_version !== undefined &&
    !currentReadonly.value,
)
const blockerMessage = computed(() => {
  const count = undecidedMembers.value.length
  if (count === 0)
    return 'No submission is left to survive — discard or release them all.'
  return `${count} submissions are still undecided — this group has more than one surviving entry.`
})
/** The ignore dialog names what ignoring does, which differs by kind. */
const ignoreMessage = computed(() => {
  if (isContest.value) {
    return `Ignoring takes this sponsor out of the match pool and clears its claim on angel ${detail.value?.group_key ?? ''}. The other sponsor keeps the only claim. The decision is applied when you save.`
  }
  return "Ignoring destroys this row's adjudicated data — it is reduced to its identity skeleton. Un-ignore later restores the raw baseline values and loses the edits. The decision is applied when you save."
})
/** What a not-duplicate release does differs by entity. */
const releaseMessage = computed(() => {
  if (entity.value === 'child')
    return 'Not duplicate gives this submission its own angel letter in the family — a new angel with its own sheet and its own sponsor assignment. The decision is applied when you save.'
  if (entity.value === 'sponsor')
    return 'Not duplicate only clears the duplicate flag; this submission already owns its own sponsor id, and both submissions stay separate sponsors. The decision is applied when you save.'
  return 'Not duplicate gives this submission a new family with a new family number. Its children stay where they are until you reassign them, and the decision is applied when you save.'
})
const releaseTitle = computed(() => {
  if (entity.value === 'child') return 'Give this submission its own angel?'
  if (entity.value === 'sponsor') return 'Keep both sponsors?'
  return 'Give this submission a new family?'
})
const auditHint = computed(() => {
  if (!detail.value) return ''
  if (undecidedMembers.value.length !== 1) return blockerMessage.value
  if (pendingResolution.value)
    return 'Every other submission is decided. Mark audited carries the Current column onto the surviving entry and records the group audited; Mark resolved finalizes it as stored and records the group resolved.'
  if (isDirty.value)
    return 'Marks the group audited; you choose whether to save the unsaved changes first.'
  if (detail.value.status === 'audited')
    return 'The group is audited; auditing again reconciles the final rows again.'
  return 'Marks the group audited and reconciles the affected final rows.'
})
const resolveHint = computed(
  () =>
    'Every other submission is decided. Mark resolved finalizes the surviving entry as stored, dropping Current-column edits; released entries are audited on their own pages.',
)
const auditConfirmMessage = computed(() => {
  const fields = touched.value.size
  const decisions = pending.value.size
  if (pendingResolution.value)
    return `This group has unsaved changes: ${fields} field(s) in the current column and ${decisions} member decision(s). 'Save and mark audited' keeps the current values and records the group audited; 'Mark resolved without saving' drops them and finalizes the surviving entry as stored.`
  return `This group has unsaved changes: ${fields} field(s) in the current column and ${decisions} member decision(s). The member decisions are saved either way; the current column's edits are kept only by 'Save and mark audited'.`
})
const currentBindingText = computed(() => {
  if (!boundMember.value) return ''
  if (bindingLocked.value)
    return `Current column: the merged entry is written to ${boundMember.value.zite_record_id}, not the surviving entry.`
  if (
    undecidedMembers.value.length === 1 &&
    boundMember.value.row_key === survivingEntry.value?.row_key
  ) {
    return `Current column: the surviving entry, ${boundMember.value.zite_record_id}.`
  }
  return `Current column: provisional — the submission the screening run kept, ${boundMember.value.zite_record_id}.`
})
const lockedText = computed(() => {
  if (!boundMember.value) return ''
  return `The current column still holds unsaved edits for ${boundMember.value.zite_record_id}. Save or reset them before it moves to another row.`
})

useDirtyGuard(isDirty)

/** The raw fields the group's submissions disagree or differ on. */
const rawFields = computed<string[]>(() => {
  const fields: string[] = []
  for (const member of members.value) {
    for (const key of Object.keys(member.raw ?? {})) {
      if (IDENTITY_FIELDS.has(key) || fields.includes(key)) continue
      fields.push(key)
    }
  }
  // Row order matches the individual audit pages: the editor's field
  // order first, then raw-only fields in submission order.
  const order = ENTITY_FIELDS[entity.value].map((spec) => spec.field)
  return [
    ...order.filter((field) => fields.includes(field)),
    ...fields.filter((field) => !order.includes(field)),
  ]
})
/** The editable cells of the Current column: every one is written on save. */
const editableColumnFields = computed<string[]>(() =>
  rawFields.value.filter((field) => editableFields.value.has(field)),
)
/** The column's merged values differ from the bound row's stored values. */
const mergeDiffers = computed(
  () =>
    columnWritable.value &&
    editableColumnFields.value.some((field) =>
      differs(currentRow.value?.[field], boundMember.value?.screened?.[field]),
    ),
)

const entityHint = computed(() => {
  // A contest's explainer block says what each decision does.
  if (isContest.value) return ''
  if (entity.value === 'child') {
    return 'Not duplicate gives this submission its own angel letter in the same family: it becomes a second angel of that family, with its own sheet and its own sponsor assignment. Ignore destroys this row.'
  }
  if (entity.value === 'sponsor') {
    return 'Not duplicate only clears the duplicate flag; this submission already owns its own sponsor id. Ignore destroys this row.'
  }
  return "This group's submissions share one family row. Ignore drops this registration and keeps the family — destroy the family from the family's own row. Not duplicate creates a new family with a new number (you will be asked to confirm); its children stay where they are until you reassign them."
})

/** A sponsor's claimed angel ids, as submitted. */
function assignedAngelOf(member: DuplicationMember): string {
  return show(member.raw?.prior_assigned_angel_ids)
}

/** Family choices for each child of a split family group. */
const familyOptions = computed(() => {
  const options: { label: string; value: number }[] = []
  const survivor = survivingEntry.value
  if (survivor) {
    const id = Number(survivor.row_key)
    if (!Number.isNaN(id))
      options.push({ label: `Surviving family (#${id})`, value: id })
  }
  for (const member of members.value) {
    if (effectiveState(member) !== 'released') continue
    const idStr = member.assigned_id ?? member.row_key
    const id = Number(idStr)
    if (!Number.isNaN(id))
      options.push({ label: `Released family (#${id})`, value: id })
  }
  return options
})

const childrenChanged = computed(() => {
  if (!detail.value) return false
  return detail.value.children.some((child) => {
    const chosen = childrenDraft[child.zite_record_id]
    return chosen !== undefined && chosen !== child.family_id
  })
})

/** Map each child's zite record id to the member record id it was submitted with. */
const childSource = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {}
  for (const member of members.value) {
    for (const child of member.children) {
      map[child.zite_record_id] = member.zite_record_id
    }
  }
  return map
})

function submittedWith(childId: string): string {
  return childSource.value[childId] ?? '—'
}

/**
 * Whether the group's submissions conflict on one field.
 *
 * Matching values do not conflict, and neither does a field one
 * submission leaves blank while another fills in.
 */
function conflicts(field: string): boolean {
  const values = new Set<string>()
  for (const member of members.value) {
    const value = member.raw?.[field]
    if (value === null || value === undefined || value === '') continue
    values.add(String(value))
  }
  return values.size > 1
}

function rowClass(field: string): string {
  return conflicts(field) ? 'diff-changed' : ''
}

function labelOf(field: string): string {
  return labels.value[field] ?? field
}

function show(value: unknown): string {
  return normalizeValue(value) || '—'
}

function isEditable(field: string): boolean {
  return editableFields.value.has(field)
}

/** The URL of one neighbouring group, keeping the list's filters. */
function neighbourTo(key: string): string {
  const path = `/registry/duplications/${encodeURIComponent(key)}`
  return carriedQuery.value ? `${path}?${carriedQuery.value}` : path
}

/** The auditor changed the field: the column differs from every submission. */
function currentDiffers(field: string): boolean {
  const row = currentRow.value
  if (!row) return false
  if (conflicts(field)) return false
  // An unsaved edit counts: the auditor's draft is the value the column shows.
  const shown = touched.value.has(field) ? draft[field] : row[field]
  const current = normalizeValue(shown)
  return members.value.every(
    (member) => normalizeValue(member.raw?.[field]) !== current,
  )
}

/** Bind the column to the row the server writes the merged entry to. */
function rebind(): void {
  const key = detail.value?.current_row_key ?? null
  boundKey.value = key
  pinned.value = !!key && key !== preferredMember.value?.row_key
}

/** Seed the editable cells from the merged row; the pin is left alone. */
function seedDraft(): void {
  for (const key of Object.keys(draft)) delete draft[key]
  touched.value = new Set()
  for (const field of editableColumnFields.value) {
    draft[field] = currentRow.value?.[field] ?? ''
  }
}

function resetDraft(): void {
  rebind()
  seedDraft()
}

function resetChildrenDraft(): void {
  for (const key of Object.keys(childrenDraft)) delete childrenDraft[key]
  for (const child of detail.value?.children ?? []) {
    childrenDraft[child.zite_record_id] = child.family_id ?? null
  }
}

function setField(field: string, value: unknown): void {
  if (currentReadonly.value) return
  // An edit holds the column on the row it is typed into.
  boundKey.value = boundMember.value?.row_key ?? null
  pinned.value = true
  draft[field] = value
  const next = new Set(touched.value)
  next.add(field)
  touched.value = next
  notice.value = null
}

/** Pick which sponsor number the merged entry keeps; only when no edits are held. */
function pickSponsor(rowKey: string): void {
  const member = members.value.find((candidate) => candidate.row_key === rowKey)
  if (!member || isIgnored(member) || touched.value.size > 0) return
  boundKey.value = rowKey
  pinned.value = true
  seedDraft()
  notice.value = null
}

/** The whole editable column: touched cells take the draft, the rest the merged value. */
function payload(): Record<string, unknown> {
  const body: Record<string, unknown> = {}
  for (const field of editableColumnFields.value) {
    const value = touched.value.has(field)
      ? draft[field]
      : currentRow.value?.[field]
    body[field] = NUMERIC_FIELDS.has(field)
      ? toAge(value)
      : normalizeValue(value)
        ? String(value)
        : null
  }
  return body
}

async function load(): Promise<void> {
  if (!seasonName.value) {
    loadError.value = 'No active season loaded.'
    return
  }
  if (!groupId.value) {
    loadError.value = 'No duplicate group selected.'
    return
  }
  loading.value = true
  loadError.value = null
  submitError.value = null
  stale.value = false
  notice.value = null
  pending.value = new Map()
  try {
    detail.value = await getDuplication(
      seasonName.value,
      groupId.value,
      filters.value,
    )
    resetDraft()
    resetChildrenDraft()
  } catch (failure) {
    loadError.value =
      failure instanceof Error ? failure.message : 'detail request failed'
  } finally {
    loading.value = false
  }
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : 'request failed'
}

/** The decision a member carries: the pending one, else the stored one. */
function decisionOf(member: DuplicationMember): DuplicationDecision | null {
  const chosen = pending.value.get(member.zite_record_id)
  if (chosen) return chosen
  const stored = member.decision
  return stored === 'not_duplicate' || stored === 'ignore' ? stored : null
}

/** The member's stored decision, when it has one. */
function storedDecisionOf(member: DuplicationMember): DuplicationDecision | null {
  const stored = member.decision
  return stored === 'not_duplicate' || stored === 'ignore' ? stored : null
}

/** The member's effective decision: a pending "clear" is undecided again,
 *  not a decision — otherwise a queued un-check would count as decided. */
function effectiveDecisionOf(
  member: DuplicationMember,
): DuplicationDecision | null {
  if (pending.value.get(member.zite_record_id) === 'clear') return null
  return decisionOf(member)
}

/** The effective state of a member from its effective decision. */
function effectiveState(
  member: DuplicationMember,
): 'surviving' | 'released' | 'discarded' {
  const decision = effectiveDecisionOf(member)
  if (decision === 'not_duplicate') return 'released'
  if (decision === 'ignore') return 'discarded'
  return 'surviving'
}

/** Human label for the member's effective state. */
function stateLabel(member: DuplicationMember): string {
  const state = effectiveState(member)
  if (state === 'surviving') return 'surviving entry'
  if (state === 'released') return 'released — its own entry now'
  return 'discarded'
}

/** Member-state badge class: colour follows the adjudication state. */
function memberStateClass(member: DuplicationMember): string {
  const state = effectiveState(member)
  if (state === 'surviving') return 'status-audited'
  if (state === 'released') return 'status-new'
  return 'status-ignored'
}

/** The member's assigned sponsor id, when its row carries one. */
function memberSponsored(member: DuplicationMember): number | null {
  const id = member.screened?.assigned_sponsor_id
  return id === null || id === undefined ? null : Number(id)
}

/** A child matched to a sponsor cannot be discarded (unassign it first). */
function ignoreBlocked(member: DuplicationMember): boolean {
  return entity.value === 'child' && memberSponsored(member) !== null
}

/** A child with no family cannot be released (audit it first to attach one). */
function releaseBlocked(member: DuplicationMember): boolean {
  return entity.value === 'child' && member.screened?.family_id == null
}

/** Link to a released member's own row page. */
function rowUrl(member: DuplicationMember): string {
  return `/registry/${SEGMENT[entity.value]}/${encodeURIComponent(member.row_key)}`
}

/** Text for the released-member link. */
function rowLinkText(member: DuplicationMember): string {
  if (member.row_status === 'audited')
    return 'Open its own row — already audited'
  return 'Open its own row — still needs its own audit'
}

/** Toggle one member's decision; the change is applied when saving.

    Un-checking a decision that is already saved on the server queues a
    "clear" so saving undoes the stored decision; un-checking a merely
    pending choice simply drops it. */
function toggleDecision(
  member: DuplicationMember,
  decision: DuplicationDecision,
): void {
  const next = new Map(pending.value)
  const chosen = pending.value.get(member.zite_record_id)
  if (chosen === decision) {
    if (storedDecisionOf(member) === decision) {
      next.set(member.zite_record_id, 'clear')
    } else {
      next.delete(member.zite_record_id)
    }
  } else if (chosen === undefined && storedDecisionOf(member) === decision) {
    // A stored decision being re-clicked means "deselect it".
    next.set(member.zite_record_id, 'clear')
  } else {
    next.set(member.zite_record_id, decision)
  }
  pending.value = next
  notice.value = null
}

/** The browser toggles these boxes natively; @change is the single state
 * driver and then snaps the visual to decisionOf. Replaces @click.prevent:
 * a prevented click makes Chromium revert checkedness after dispatch
 * (legacy canceled activation), which stomped Vue's patch. */
function onNotDuplicateChange(event: Event, member: DuplicationMember): void {
  askNotDuplicate(member)
  const box = event.target as HTMLInputElement
  box.checked = decisionOf(member) === 'not_duplicate'
}

function onIgnoreChange(event: Event, member: DuplicationMember): void {
  askIgnore(member)
  const box = event.target as HTMLInputElement
  box.checked = decisionOf(member) === 'ignore'
}

function askIgnore(member: DuplicationMember): void {
  // Already ignored (stored or pending): the click un-ignores, so no dialog.
  if (decisionOf(member) === 'ignore') {
    toggleDecision(member, 'ignore')
    return
  }
  ignoreTarget.value = member
}

/** Confirm the pending ignore; it is applied when saving. */
function confirmIgnore(): void {
  const target = ignoreTarget.value
  ignoreTarget.value = null
  if (target) toggleDecision(target, 'ignore')
}

/** Confirm a release before the decision; applied when saving.

    Un-toggling an already-released member stays a direct click. */
function askNotDuplicate(member: DuplicationMember): void {
  if (decisionOf(member) === 'not_duplicate') {
    toggleDecision(member, 'not_duplicate')
    return
  }
  releaseTarget.value = member
}

function confirmRelease(): void {
  const target = releaseTarget.value
  releaseTarget.value = null
  if (target) toggleDecision(target, 'not_duplicate')
}

/** Ask what to do with unsaved changes, then audit or resolve the group.
 *
 *  `resolved` chooses the value-free mode. The active mode's button carries
 *  the Current column (audited) or omits it (resolved); a dirty draft opens
 *  the shared dialog, whose primary keeps the values and whose alternate
 *  drops them.
 */
async function markAudited(resolved = false): Promise<void> {
  if (!detail.value || saving.value) return
  if (undecidedMembers.value.length !== 1) {
    blockerOpen.value = true
    return
  }
  if (isDirty.value) {
    auditConfirm.value = true
    return
  }
  if (pendingResolution.value) {
    await performAudit(
      resolved || !columnWritable.value ? undefined : payload(),
    )
    return
  }
  // Non-pending states keep the single Mark audited flow.
  await performAudit(mergeDiffers.value ? payload() : undefined)
}

/** Post every pending member decision and update the local detail. */
async function postPendingDecisions(): Promise<void> {
  if (!detail.value) return
  for (const [recordId, decision] of pending.value) {
    const target = members.value.find(
      (candidate) => candidate.zite_record_id === recordId,
    )
    if (!target) continue
    detail.value = await decideDuplication(
      seasonName.value,
      groupId.value,
      recordId,
      decision,
      target.row_version,
      filters.value,
    )
  }
  pending.value = new Map()
}

/** Mark the group audited with an optional values payload; a sponsor pick rides along. */
async function performAudit(values?: Record<string, unknown>): Promise<void> {
  if (!detail.value || saving.value) return
  saving.value = true
  submitError.value = null
  stale.value = false
  notice.value = null
  try {
    const resolving = resolvedAdjudication.value
    const bound = boundMember.value
    const version = bound?.row_version
    const sent: Record<string, unknown> = resolving ? {} : { ...(values ?? {}) }
    // The pick rides only with carried values: a value-free resolve keeps
    // the surviving row and never targets another member's sponsor number.
    if (
      !resolving &&
      values !== undefined &&
      isSponsorGroup.value &&
      boundSponsorNumber.value !== null
    )
      sent.sponsor_id = boundSponsorNumber.value
    const body: Record<string, unknown> = {}
    if (Object.keys(sent).length > 0) body.values = sent
    if (version !== null && version !== undefined)
      body.expected_version = version
    detail.value = await auditDuplication(
      seasonName.value,
      groupId.value,
      filters.value,
      body,
    )
    pending.value = new Map()
    resetDraft()
    resetChildrenDraft()
    notice.value =
      detail.value?.status === 'resolved'
        ? 'Duplication resolved.'
        : 'Duplication marked audited.'
  } catch (failure) {
    stale.value = failure instanceof ApiError && failure.status === 412
    submitError.value = messageOf(failure)
  } finally {
    saving.value = false
  }
}

/** Undo the group's audit (admin): the entry row returns to new. */
async function performUndo(): Promise<void> {
  if (!detail.value || saving.value) return
  const undoingResolve = detail.value.status === 'resolved'
  saving.value = true
  submitError.value = null
  stale.value = false
  notice.value = null
  try {
    detail.value = await undoDuplicationAudit(
      seasonName.value,
      groupId.value,
      filters.value,
    )
    pending.value = new Map()
    resetDraft()
    resetChildrenDraft()
    notice.value = undoingResolve ? 'Resolve undone.' : 'Audit undone.'
  } catch (failure) {
    submitError.value = messageOf(failure)
  } finally {
    saving.value = false
  }
}

/** Save the edited current values onto the group's screened row. */
async function save(): Promise<void> {
  const member = boundMember.value
  const version = member?.row_version
  if (!member || version === null || version === undefined) return
  const writesColumn =
    columnWritable.value && (touched.value.size > 0 || mergeDiffers.value)
  if (!writesColumn && pending.value.size === 0) return
  saving.value = true
  submitError.value = null
  stale.value = false
  notice.value = null
  try {
    // The decisions first: a decision can bump the current row's version.
    for (const [recordId, decision] of pending.value) {
      const target = members.value.find(
        (candidate) => candidate.zite_record_id === recordId,
      )
      if (!target) continue
      detail.value = await decideDuplication(
        seasonName.value,
        groupId.value,
        recordId,
        decision,
        target.row_version,
        filters.value,
      )
    }
    // The whole column, with the version the decisions left behind.
    if (writesColumn) {
      const current = boundMember.value
      const currentVersion = current?.row_version
      if (current && currentVersion !== null && currentVersion !== undefined) {
        const updated = await patchEntity(
          seasonName.value,
          entity.value,
          currentKey.value,
          payload() as EntityPatch,
          currentVersion,
        )
        const saved = updated.row as Record<string, unknown>
        current.screened = saved
        current.row_version = updated.row_version
        // The saved row now is the merged entry until the next reload.
        if (detail.value)
          detail.value.current = Object.fromEntries(
            editableColumnFields.value.map((field) => [field, saved[field]]),
          )
      }
    }
    const decided = pending.value.size
    const edited = writesColumn ? editableColumnFields.value.length : 0
    pending.value = new Map()
    seedDraft()
    notice.value = `Saved ${decided} decision(s) and ${edited} field(s).`
  } catch (failure) {
    stale.value = failure instanceof ApiError && failure.status === 412
    submitError.value = messageOf(failure)
  } finally {
    saving.value = false
  }
}

/** Save the pending edits, then audit the group with the current values. */
async function confirmAuditSave(): Promise<void> {
  auditConfirm.value = false
  await postPendingDecisions()
  if (submitError.value) return
  await performAudit(columnWritable.value ? payload() : undefined)
}

/** Drop local edits and member decisions, then audit the stored values. */
async function confirmAuditDiscard(): Promise<void> {
  auditConfirm.value = false
  await postPendingDecisions()
  if (submitError.value) return
  seedDraft()
  await performAudit()
}

function setChildFamily(recordId: string, familyId: string): void {
  const id = familyId === '' ? null : Number(familyId)
  childrenDraft[recordId] = Number.isNaN(id) ? null : id
}

async function saveChildren(): Promise<void> {
  if (!detail.value || saving.value) return
  const assignments: Record<string, number> = {}
  for (const child of detail.value.children) {
    const chosen = childrenDraft[child.zite_record_id]
    if (
      chosen !== undefined &&
      chosen !== null &&
      chosen !== child.family_id
    ) {
      assignments[child.zite_record_id] = chosen
    }
  }
  if (Object.keys(assignments).length === 0) return
  saving.value = true
  submitError.value = null
  notice.value = null
  try {
    detail.value = await assignDuplicationChildren(
      seasonName.value,
      groupId.value,
      assignments,
      filters.value,
    )
    resetChildrenDraft()
    notice.value = 'Family assignments saved.'
  } catch (failure) {
    submitError.value = messageOf(failure)
  } finally {
    saving.value = false
  }
}

watch(groupId, () => void load())
onMounted(() => {
  void load()
})
</script>

<template>
  <section>
    <p v-if="loading && !detail" role="status">Loading group…</p>
    <p
      v-else-if="loadError"
      class="error-text"
      role="alert"
      data-testid="detail-error"
    >
      {{ loadError }} <button type="button" @click="load">Retry</button>
    </p>

    <template v-else-if="detail">
      <div class="status-line" style="justify-content: space-between">
        <div class="status-line">
          <AuditBackLink :to="listUrl" label="All duplications" />
          <h1 v-if="isContest" style="margin: 0" data-testid="contested-angel-id">
            Angel ID {{ detail.group_key }}
          </h1>
          <h1 v-else style="margin: 0">Group {{ detail.group_key }}</h1>
          <span
            v-if="isContest"
            class="badge check-warn"
            data-testid="kind-label"
          >
            {{ DUPLICATION_KIND_LABELS.angel_claim_conflict }}
          </span>
          <span class="badge">{{ detail.entity }}</span>
          <StatusBadge :status="detail.status" />
        </div>
        <div class="status-line">
          <button
            v-if="
              canAudit &&
              (detail.status !== 'resolved' || !detail.audited_at)
            "
            type="button"
            :class="detail.status === 'audited' ? '' : 'primary'"
            :disabled="saving"
            :title="auditHint"
            data-testid="mark-audited"
            @click="markAudited(false)"
          >
            {{ detail.status === 'audited' ? 'Re-audit' : 'Mark audited' }}
          </button>
          <button
            v-if="canAudit && pendingResolution"
            type="button"
            :disabled="saving"
            :title="resolveHint"
            data-testid="mark-resolved"
            @click="markAudited(true)"
          >
            Mark resolved
          </button>
          <button
            v-if="
              (detail.status === 'audited' || detail.status === 'resolved') &&
              isAdmin
            "
            type="button"
            :disabled="saving || currentLocked"
            :title="
              detail.status === 'resolved'
                ? 'Undo the resolve: the entry returns to new and the group re-enters the queue.'
                : 'Undo the audit: the entry returns to new so its values can change.'
            "
            data-testid="undo-audit"
            @click="performUndo"
          >
            {{ detail.status === 'resolved' ? 'Undo resolve' : 'Undo audit' }}
          </button>
        </div>
      </div>
      <div
        v-if="isContest"
        class="card"
        style="margin-bottom: 1rem"
        data-testid="contest-explainer"
      >
        <p style="margin-top: 0">
          Two sponsors claim the child with angel ID
          <strong>{{ detail.group_key }}</strong>. Only one can keep it.
        </p>
        <ul class="muted" style="margin-bottom: 0">
          <li>
            <strong>Ignore</strong> settles the contest. The ignored sponsor
            leaves the match pool and its claim is cleared; the other sponsor
            holds the only claim.
          </li>
          <li>
            <strong>Not duplicate</strong> settles nothing. Both sponsors keep
            their claim and only the duplicate flag clears, so the lower
            sponsor id keeps the child.
          </li>
        </ul>
        <p class="muted" style="margin-bottom: 0">
          The screen suggests the later sign-up as survivor, because the
          generic placeholder sponsor was created first.
        </p>
      </div>
      <p class="muted">
        {{ members.length }} submission(s). The columns are the raw
        <template v-if="resolvedAdjudication">
          submissions; every submission but one is decided, so the surviving
          entry is marked resolved as stored — released submissions are
          audited on their own pages.
        </template>
        <template v-else>
          submissions; the last column is the group's merged entry and can be
          edited.
        </template>
      </p>

      <p
        v-if="submitError"
        class="error-text"
        role="alert"
        data-testid="decision-error"
      >
        {{ submitError }}
        <button v-if="stale" type="button" @click="load">Reload</button>
      </p>
      <p v-if="notice" class="notice" data-testid="decision-notice">
        {{ notice }}
      </p>

      <div style="overflow-x: auto">
        <table class="data editor-table">
          <colgroup>
            <col style="width: 18%" />
            <col
              v-for="member in members"
              :key="member.zite_record_id"
              style="width: 22%"
            />
            <col v-if="!resolvedAdjudication" style="width: 28%" />
          </colgroup>
          <thead>
            <tr>
              <th>Field</th>
              <th
                v-for="member in members"
                :key="member.zite_record_id"
                :data-member="member.zite_record_id"
              >
                <div>{{ member.zite_record_id }}</div>
                <div class="muted">{{ formatTime(member.created) }}</div>
                <div data-testid="member-state">
                  <span
                    class="badge"
                    :class="memberStateClass(member)"
                    >{{ stateLabel(member) }}</span
                  >
                </div>
                <div data-testid="member-row-status">
                  <StatusBadge :status="member.row_status" />
                  <span
                    v-if="memberSponsored(member)"
                    class="badge check-ok"
                    data-testid="member-sponsored"
                  >
                    sponsor {{ memberSponsored(member) }}
                  </span>
                </div>
                <span
                  v-if="member.survivor"
                  class="badge check-ok"
                  data-testid="suggested-survivor"
                  :data-member="member.zite_record_id"
                >
                  suggested survivor
                </span>
                <div v-if="canAudit" class="status-line" style="gap: 0.5rem">
                  <label class="muted">
                    <input
                      type="checkbox"
                      data-testid="not-duplicate"
                      :aria-label="`Not duplicate for ${member.zite_record_id}`"
                      :checked="decisionOf(member) === 'not_duplicate'"
                      :disabled="saving || releaseBlocked(member)"
                      :title="
                        releaseBlocked(member)
                          ? 'no family yet — audit this child first to attach it to a family'
                          : undefined
                      "
                      @change="onNotDuplicateChange($event, member)"
                    />
                    Not duplicate
                  </label>
                  <label class="muted">
                    <input
                      type="checkbox"
                      data-testid="ignore"
                      :aria-label="`Ignore for ${member.zite_record_id}`"
                      :checked="decisionOf(member) === 'ignore'"
                      :disabled="saving || ignoreBlocked(member)"
                      :title="
                        ignoreBlocked(member)
                          ? `matched to sponsor ${memberSponsored(member)} — unassign it before ignoring`
                          : undefined
                      "
                      @change="onIgnoreChange($event, member)"
                    />
                    Ignore
                  </label>
                </div>
                <div v-if="isContest" data-testid="member-angel-claim">
                  Assigned Angel ID: {{ assignedAngelOf(member) }}
                </div>
                <span v-if="member.assigned_id" class="muted">
                  → {{ member.assigned_id }}
                </span>
                <span
                  v-if="pending.has(member.zite_record_id)"
                  class="badge check-warn"
                  data-testid="pending-decision"
                >
                  unsaved
                </span>
                <div v-if="effectiveState(member) === 'released'">
                  <RouterLink
                    :to="rowUrl(member)"
                    data-testid="released-link"
                  >
                    {{ rowLinkText(member) }}
                  </RouterLink>
                </div>
                <div
                  v-if="member.children.length > 0"
                  data-testid="member-children"
                >
                  <div class="muted">Children submitted with this entry</div>
                  <ul>
                    <li
                      v-for="child in member.children"
                      :key="child.zite_record_id"
                    >
                      {{ child.first_name ?? '—' }} · {{ child.dob ?? '—' }}
                    </li>
                  </ul>
                </div>
              </th>
              <th v-if="!resolvedAdjudication">
                <div>Current (editable)</div>
                <div class="muted" data-testid="current-explainer">
                  <template v-if="currentLocked">
                    This entry is audited and matched to a sponsor — its
                    values are final. The new submission is only recorded
                    as a duplicate; it never overwrites the audited data.
                  </template>
                  <template v-else>
                    The group's merged entry: the newest submission's
                    values, with older submissions filling the blanks.
                  </template>
                </div>
                <div v-if="boundMember" data-testid="current-binding">
                  {{ currentBindingText }}
                </div>
                <div
                  v-if="bindingLocked && touched.size > 0"
                  class="muted"
                  data-testid="binding-locked"
                >
                  {{ lockedText }}
                </div>
                <div
                  v-if="currentReadonly"
                  class="muted"
                  data-testid="current-readonly"
                >
                  This row is audited — its values are final.
                </div>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="isSponsorGroup" data-field="sponsor_id">
              <td>Sponsor number</td>
              <td
                v-for="member in members"
                :key="member.zite_record_id"
                :data-member="member.zite_record_id"
              >
                {{ sponsorNumberOf(member) ?? '—' }}
              </td>
              <td v-if="!resolvedAdjudication">
                <select
                  :value="boundMember?.row_key ?? ''"
                  aria-label="Sponsor number"
                  data-testid="sponsor-pick"
                  :disabled="saving || currentReadonly || touched.size > 0 || !canAudit"
                  @change="
                    pickSponsor(($event.target as HTMLSelectElement).value)
                  "
                >
                  <option
                    v-for="member in members"
                    :key="member.zite_record_id"
                    :value="member.row_key"
                    :disabled="isIgnored(member)"
                    :title="
                      isIgnored(member)
                        ? 'ignored — un-ignore that row on its own row first'
                        : undefined
                    "
                  >
                    {{ sponsorNumberOf(member) ?? '—'
                    }}{{ isIgnored(member) ? ' (ignored)' : '' }}
                  </option>
                </select>
                <p class="muted" style="margin: 0.25rem 0 0">
                  The merged entry is written onto that sponsor's row, so the
                  entry keeps that sponsor number.
                </p>
                <p
                  v-if="hasIgnoredMember"
                  class="muted"
                  style="margin: 0.25rem 0 0"
                  data-testid="sponsor-ignored-hint"
                >
                  An ignored submission cannot be picked: ignored — un-ignore that
                  row on its own row first.
                </p>
              </td>
            </tr>
            <tr
              v-for="field in rawFields"
              :key="field"
              :class="rowClass(field)"
              :data-field="field"
            >
              <td>
                {{ labelOf(field) }}
                <span v-if="conflicts(field)" class="badge check-bad">conflict</span>
                <span
                  v-if="currentDiffers(field)"
                  class="badge check-warn"
                  data-testid="diff-marker"
                >
                  differs
                </span>
              </td>
              <td
                v-for="member in members"
                :key="member.zite_record_id"
                :data-member="member.zite_record_id"
              >
                {{ show(member.raw?.[field]) }}
              </td>
              <td v-if="!resolvedAdjudication">
                <input
                  v-if="isEditable(field)"
                  :name="field"
                  type="text"
                  :value="(draft[field] as string)"
                  :data-field="field"
                  :readonly="currentReadonly || !canAudit"
                  @input="
                    setField(
                      field,
                      ($event.target as HTMLInputElement).value,
                    )
                  "
                />
                <span v-else>{{ show(currentRow?.[field]) }}</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <p v-if="entityHint" class="muted" style="margin-top: 0.75rem">{{ entityHint }}</p>

      <div
        v-if="detail.children.length > 0"
        class="card"
        style="margin-top: 1rem"
        data-testid="group-children"
      >
        <h3 style="margin-top: 0">Children in this group</h3>
        <p class="muted">
          These children are matched to each entry by submission time as a hint,
          not a decision — the auditor still assigns them below.
        </p>
        <p class="muted">Children left alone stay with the surviving family.</p>
        <table class="data">
          <thead>
            <tr>
              <th>Name</th>
              <th>Date of birth</th>
              <th>Submitted with</th>
              <th>Current family</th>
              <th>Audit</th>
              <th>Sponsor</th>
              <th>Assign to</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="child in detail.children"
              :key="child.zite_record_id"
              :data-child="child.zite_record_id"
            >
              <td>{{ child.first_name ?? '—' }}</td>
              <td>{{ child.dob ?? '—' }}</td>
              <td>{{ submittedWith(child.zite_record_id) }}</td>
              <td>{{ child.family_id ?? '—' }}</td>
              <td data-testid="child-status">
                <StatusBadge :status="child.status" />
              </td>
              <td data-testid="child-sponsor">
                <span
                  v-if="child.assigned_sponsor_id"
                  class="badge check-ok"
                >
                  sponsor {{ child.assigned_sponsor_id }}
                </span>
                <template v-else>—</template>
              </td>
              <td>
                <select
                  :value="childrenDraft[child.zite_record_id] ?? ''"
                  data-testid="child-family-select"
                  :disabled="!canAudit"
                  @change="
                    setChildFamily(
                      child.zite_record_id,
                      ($event.target as HTMLSelectElement).value,
                    )
                  "
                >
                  <option value="">—</option>
                  <option
                    v-for="option in familyOptions"
                    :key="option.value"
                    :value="option.value"
                  >
                    {{ option.label }}
                  </option>
                </select>
              </td>
            </tr>
          </tbody>
        </table>
        <div class="status-line" style="margin-top: 0.75rem">
          <button
            v-if="canAudit"
            type="button"
            class="primary"
            :disabled="saving || !childrenChanged"
            data-testid="save-children"
            @click="saveChildren"
          >
            Save the family assignments
          </button>
        </div>
      </div>

      <div class="status-line" style="margin-top: 0.75rem">
        <RouterLink
          v-if="detail.previous"
          class="chip"
          :to="neighbourTo(detail.previous.key)"
          data-testid="previous-entry"
        >
          ← Previous {{ detail.previous.label }}
        </RouterLink>
        <span v-else class="chip muted" data-testid="previous-entry">
          ← Previous
        </span>
        <RouterLink
          v-if="detail.next"
          class="chip"
          :to="neighbourTo(detail.next.key)"
          data-testid="next-entry"
        >
          Next {{ detail.next.label }} →
        </RouterLink>
        <span v-else class="chip muted" data-testid="next-entry">Next →</span>
      </div>

      <div v-if="canAudit" class="status-line" style="margin-top: 0.75rem">
        <button
          type="button"
          class="primary"
          :disabled="saving || (!isDirty && !mergeDiffers)"
          data-testid="save"
          @click="save"
        >
          {{ resolvedAdjudication ? 'Save decisions' : 'Save current values' }}
        </button>
        <button type="button" :disabled="saving || !isDirty" @click="resetDraft">
          Reset local edits
        </button>
        <span v-if="isDirty" class="muted">
          {{ touched.size }} field(s) changed but not saved
        </span>
      </div>

      <p v-if="!isContest" class="muted" style="margin-top: 0.75rem">
        A field conflicts when the submissions disagree on it; a field one
        submission leaves blank while another fills in does not conflict.
        “Not duplicate” gives the submission its own unique id; “Ignore”
        destroys the adjudicated row. Both are recorded against the group
        when you save.
      </p>

      <ConfirmDialog
        :open="ignoreTarget !== null"
        title="Ignore this submission?"
        :message="ignoreMessage"
        confirm-label="Ignore on save"
        dangerous
        @confirm="confirmIgnore"
        @cancel="ignoreTarget = null"
      />

      <ConfirmDialog
        :open="releaseTarget !== null"
        :title="releaseTitle"
        :message="releaseMessage"
        confirm-label="Not duplicate on save"
        @confirm="confirmRelease"
        @cancel="releaseTarget = null"
      />

      <ConfirmDialog
        :open="auditConfirm"
        title="Unsaved changes"
        :message="auditConfirmMessage"
        confirm-label="Save and mark audited"
        :alternate-label="
          pendingResolution
            ? 'Mark resolved without saving'
            : 'Mark audited without saving'
        "
        @confirm="confirmAuditSave"
        @alternate="confirmAuditDiscard"
        @cancel="auditConfirm = false"
      />

      <ConfirmDialog
        :open="blockerOpen"
        title="This group cannot be audited yet"
        :message="blockerMessage"
        confirm-label="Close"
        @confirm="blockerOpen = false"
        @cancel="blockerOpen = false"
      />
    </template>
  </section>
</template>
