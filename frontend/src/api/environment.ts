/**
 * Deployment-lane lookup (docs/environments-plan.md §2.6).
 *
 * The SPA warns its users on a non-production lane; the name comes from
 * the API so one image serves every lane.  Any failure is treated as
 * production (no warning) — the API may simply not expose the endpoint
 * yet, e.g. an older release.
 */

import { request } from './client'

/** Lane name from the deployment, or null when it cannot be read. */
export async function fetchEnvironment(): Promise<string | null> {
  try {
    const data = await request<{ environment?: string }>(
      '/api/v1/environment',
    )
    return typeof data.environment === 'string' ? data.environment : null
  } catch {
    return null
  }
}

/** True when the lane must warn its users (anything but production). */
export function shouldWarn(lane: string | null): boolean {
  return lane !== null && lane !== 'production'
}
