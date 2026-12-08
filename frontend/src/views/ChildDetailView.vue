<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'

import { getEntity } from '../api/audit'
import { useAuditNav } from '../composables/useAuditNav'
import { useChildUnmatch, UNMATCH_MESSAGE, UNMATCH_TITLE } from '../composables/useChildUnmatch'
import { useSessionStore } from '../stores/session'
import EntityEditor from '../components/EntityEditor.vue'
import AuditBackLink from '../components/AuditBackLink.vue'
import ConfirmDialog from '../components/ConfirmDialog.vue'

const route = useRoute()
const session = useSessionStore()
const key = computed(() => String(route.params.childId ?? route.params.id ?? ''))
const familyId = computed(() => {
  const value = route.params.familyId
  return typeof value === 'string' && value ? value : null
})
/** The back button returns to the list this child was opened from. */
const { listUrl } = useAuditNav('/registry/children')

/** Only a coordinator or admin may release assignments (the API's rule). */
const canUnmatch = computed(() => session.hasRole('coordinator', 'admin'))

const editorKey = ref(0)
const sponsorId = ref<number | null>(null)
const loaded = ref(false)
const childError = ref<string | null>(null)
const {
  dialogOpen,
  busy,
  error: unmatchError,
  notice: unmatchNotice,
  openUnmatch,
  confirmUnmatch,
  cancel: cancelUnmatch,
} = useChildUnmatch()

/** The child's current sponsor comes from its own audit row. */
async function loadChild(): Promise<void> {
  const season = session.season?.name
  if (!season) return
  childError.value = null
  try {
    const detail = await getEntity(season, 'child', key.value)
    const sponsor = detail.row.assigned_sponsor_id
    sponsorId.value = typeof sponsor === 'number' ? sponsor : null
  } catch (failure) {
    childError.value =
      failure instanceof Error ? failure.message : 'child request failed'
  } finally {
    loaded.value = true
  }
}

async function confirm(): Promise<void> {
  // A successful unmatch remounts the editor and reloads the sponsor card
  // so later saves use the fresh row versions.
  if (!(await confirmUnmatch())) return
  editorKey.value += 1
  await loadChild()
}

watch(key, () => void loadChild())
onMounted(() => void loadChild())
</script>

<template>
  <section>
    <EntityEditor :key="editorKey" entity="child" :entity-key="key">
      <template #back>
        <AuditBackLink
          v-if="familyId"
          :to="`/registry/families/${familyId}`"
          :label="`Family ${familyId}`"
        />
        <AuditBackLink v-else :to="listUrl" label="All children" />
      </template>
    </EntityEditor>

    <section class="card" style="margin-top: 1rem" data-testid="child-sponsor">
      <h2 style="margin-top: 0">Sponsor</h2>
      <p v-if="childError" class="error-text" role="alert">
        {{ childError }}
      </p>
      <p v-else-if="!loaded" class="muted">Loading sponsor…</p>
      <p v-else-if="sponsorId === null" class="muted">
        This child is not matched to a sponsor.
      </p>
      <template v-else>
        <p>
          <RouterLink
            :to="`/registry/sponsors/${sponsorId}`"
            data-testid="child-sponsor-link"
          >
            Sponsor {{ sponsorId }}
          </RouterLink>
        </p>
        <button
          v-if="canUnmatch"
          type="button"
          class="danger"
          :disabled="busy"
          data-testid="unmatch-child"
          @click="openUnmatch(key)"
        >
          Unmatch from sponsor
        </button>
      </template>
      <p
        v-if="unmatchError"
        class="error-text"
        role="alert"
        data-testid="unmatch-error"
      >
        {{ unmatchError }}
      </p>
      <p v-if="unmatchNotice" class="notice" role="status" data-testid="unmatch-notice">
        {{ unmatchNotice }}
      </p>
    </section>

    <ConfirmDialog
      :open="dialogOpen"
      :title="UNMATCH_TITLE"
      :message="UNMATCH_MESSAGE"
      confirm-label="Unmatch"
      dangerous
      @confirm="confirm"
      @cancel="cancelUnmatch"
    />
  </section>
</template>
