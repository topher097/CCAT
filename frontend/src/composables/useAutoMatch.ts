/** The automatic matcher's settings, enqueue call and error/job state. */

import { ref } from 'vue'

import { ApiError } from '../api/client'
import { enqueueJob } from '../api/jobs'
import { getRunSettings } from '../api/runs'
import { useJobPopup } from './useJobPopup'

export function useAutoMatch(seasonName: () => string) {
  const { openJob } = useJobPopup()
  const autoRunning = ref(false)
  const autoError = ref<string | null>(null)
  const autoJobId = ref<number | null>(null)
  /** The stored run flags; a button that hides them would lie about the run. */
  const autoFlags = ref<{ test: boolean; skip_match: boolean }>({
    test: false,
    skip_match: false,
  })

  /** Read the matcher's stored run flags; they decide what the button runs. */
  async function loadMatchSettings(): Promise<void> {
    if (!seasonName()) return
    try {
      const settings = await getRunSettings('match')
      const run: Record<string, unknown> = settings.run ?? {}
      autoFlags.value = {
        test: run.test === true,
        skip_match: run.skip_match === true,
      }
    } catch {
      autoFlags.value = { test: false, skip_match: false }
    }
  }

  /**
   * Enqueue the automatic matcher as one job.
   *
   * The stored run flags drive the run, so the button never carries its
   * own settings; test mode and skip matching live in the configuration
   * file next to the other matchmaking settings.
   */
  async function runAutomaticMatch(): Promise<void> {
    if (!seasonName()) return
    autoRunning.value = true
    autoError.value = null
    autoJobId.value = null
    try {
      const settings = await getRunSettings('match')
      const run: Record<string, unknown> = settings.run ?? {}
      const skipMatch = run.skip_match === true
      autoFlags.value = { test: run.test === true, skip_match: skipMatch }
      const job = await enqueueJob(
        seasonName(),
        'match',
        { test: run.test === true && !skipMatch, skip_match: skipMatch },
        crypto.randomUUID(),
      )
      openJob(job.id)
    } catch (failure) {
      autoError.value =
        failure instanceof Error ? failure.message : 'match run failed'
      if (failure instanceof ApiError && failure.status === 409) {
        const jobId = failure.context.job_id
        if (typeof jobId === 'number') autoJobId.value = jobId
      }
    } finally {
      autoRunning.value = false
    }
  }

  return {
    autoRunning,
    autoError,
    autoJobId,
    autoFlags,
    loadMatchSettings,
    runAutomaticMatch,
  }
}
