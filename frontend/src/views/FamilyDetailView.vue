<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'

import { listEntities } from '../api/audit'
import { useAuditNav } from '../composables/useAuditNav'
import { useChildUnmatch, UNMATCH_MESSAGE, UNMATCH_TITLE } from '../composables/useChildUnmatch'
import { useSessionStore } from '../stores/session'
import EntityEditor from '../components/EntityEditor.vue'
import AuditBackLink from '../components/AuditBackLink.vue'
import StatusBadge from '../components/StatusBadge.vue'
import ConfirmDialog from '../components/ConfirmDialog.vue'

const route = useRoute()
const session = useSessionStore()
const key = computed(() => String(route.params.id ?? ''))
const editorKey = ref(0)
const children = ref<Record<string, unknown>[]>([])
const childrenError = ref<string | null>(null)
const {
  dialogOpen,
  busy,
  error: unmatchError,
  notice: unmatchNotice,
  openUnmatch,
  confirmUnmatch,
  cancel: cancelUnmatch,
} = useChildUnmatch()
/** The back button returns to the families list this family came from. */
const { listUrl } = useAuditNav('/registry/families')

/** Only a coordinator or admin may release assignments (the API's rule). */
const canUnmatch = computed(() => session.hasRole('coordinator', 'admin'))

async function loadChildren(): Promise<void> {
  const season = session.season?.name
  if (!season) return
  childrenError.value = null
  try {
    const familyId = Number(key.value)
    const page = await listEntities(season, 'child', {
      family_id: Number.isFinite(familyId) ? familyId : undefined,
      page_size: 200,
    })
    children.value = page.items as Record<string, unknown>[]
  } catch (failure) {
    childrenError.value =
      failure instanceof Error ? failure.message : 'children request failed'
  }
}

watch(key, () => void loadChildren())
onMounted(() => void loadChildren())

/** A successful unmatch refreshes the table and the family summary row. */
async function confirmUnmatchChild(): Promise<void> {
  if (!(await confirmUnmatch())) return
  editorKey.value += 1
  await loadChildren()
}
</script>

<template>
  <section>
    <EntityEditor :key="editorKey" entity="family" :entity-key="key">
      <template #back>
        <AuditBackLink :to="listUrl" label="All families" />
      </template>
    </EntityEditor>

    <section class="card" style="margin-top: 1rem" data-testid="family-children">
      <h2 style="margin-top: 0">Children in this family</h2>
      <p v-if="childrenError" class="error-text" role="alert">
        {{ childrenError }}
      </p>
      <p v-else-if="children.length === 0" class="muted">
        No children reference this family.
      </p>
      <table v-else class="data">
        <thead>
          <tr>
            <th>Status</th>
            <th>Record id</th>
            <th>Angel ID</th>
            <th>Children in family</th>
            <th>Name</th>
            <th>Sponsor</th>
            <th>DOB</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="child in children" :key="String(child.zite_record_id)">
            <td><StatusBadge :status="String(child.status ?? 'new')" /></td>
            <td>
              <RouterLink
                :to="`/registry/families/${key}/children/${child.zite_record_id}`"
              >
                {{ child.zite_record_id }}
              </RouterLink>
            </td>
            <td>{{ child.angel_id || '—' }}</td>
            <td>{{ Number(child.family_child_count ?? 0) }}</td>
            <td>{{ child.first_name ?? '—' }}</td>
            <td>
              <template v-if="child.assigned_sponsor_id != null">
                <span class="badge check-ok" data-testid="family-child-sponsored">
                  matched
                </span>
                <RouterLink
                  :to="`/registry/sponsors/${child.assigned_sponsor_id}`"
                  data-testid="family-child-sponsor-link"
                >
                  {{ child.assigned_sponsor_name ?? `Sponsor ${child.assigned_sponsor_id}` }}
                </RouterLink>
                <button
                  v-if="canUnmatch"
                  type="button"
                  :disabled="busy"
                  data-testid="unmatch-child"
                  @click="openUnmatch(String(child.zite_record_id))"
                >
                  Unmatch
                </button>
              </template>
              <span v-else class="badge check-unchecked" data-testid="family-child-sponsored">
                unmatched
              </span>
            </td>
            <td>{{ child.dob ?? '—' }}</td>
          </tr>
        </tbody>
      </table>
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
      @confirm="confirmUnmatchChild"
      @cancel="cancelUnmatch"
    />
  </section>
</template>
