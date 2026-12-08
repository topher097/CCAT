/** Unmatch a child from its sponsor — shared by the child and family pages. */

import { ref } from 'vue'

import { getEntity } from '../api/audit'
import { release } from '../api/manual-match'
import { useSessionStore } from '../stores/session'

export const UNMATCH_TITLE = 'Unmatch from sponsor'
export const UNMATCH_MESSAGE =
  "Unmatching clears the child's sponsor and nullifies the child's info sheet. " +
  "It also undoes the sponsor's packet dispatch. Sheets and packets become " +
  'stale until regenerated. This cannot be reversed automatically.'
export const UNMATCH_NOTICE = 'Child unmatched from its sponsor.'

export function useChildUnmatch() {
  const session = useSessionStore()
  const dialogOpen = ref(false)
  const busy = ref(false)
  const error = ref<string | null>(null)
  const notice = ref<string | null>(null)
  const childId = ref<string | null>(null)
  /** The child's row version, fetched fresh when the dialog opens. */
  let version: number | null = null

  function fail(failure: unknown): void {
    error.value =
      failure instanceof Error ? failure.message : 'unmatch request failed'
  }

  async function openUnmatch(id: string): Promise<void> {
    const season = session.season?.name
    if (!season) return
    childId.value = id
    version = null
    error.value = null
    notice.value = null
    dialogOpen.value = true
    try {
      version = (await getEntity(season, 'child', id)).row_version
    } catch (failure) {
      fail(failure)
    }
  }

  /** Confirm the unmatch; true when it succeeded (the dialog closes). */
  async function confirmUnmatch(): Promise<boolean> {
    const season = session.season?.name
    const id = childId.value
    if (!season || !id || busy.value) return false
    busy.value = true
    error.value = null
    try {
      version ??= (await getEntity(season, 'child', id)).row_version
      await release(season, {
        child_ids: [id],
        expected_versions: { [`child:${id}`]: version },
        confirm: true,
        nullify_sheets: true,
      })
      notice.value = UNMATCH_NOTICE
      cancel()
      return true
    } catch (failure) {
      fail(failure)
      return false
    } finally {
      busy.value = false
    }
  }

  function cancel(): void {
    dialogOpen.value = false
    childId.value = null
    version = null
  }

  return {
    dialogOpen,
    busy,
    error,
    notice,
    childId,
    openUnmatch,
    confirmUnmatch,
    cancel,
  }
}
