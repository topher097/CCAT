/**
 * Admin role simulation — memory only, never persisted.
 *
 * Kept outside the session store so the API client can consult the guard
 * without importing the store (and risking an import cycle). `admin` is
 * deliberately not simulatable: the dropdown itself needs a real admin.
 */

import { computed, ref } from 'vue'

export const SIMULATABLE_ROLES = [
  'read_only',
  'auditor',
  'coordinator',
] as const

export type SimulatableRole = (typeof SIMULATABLE_ROLES)[number]

export const simulatedRoles = ref<string[]>([])
export const simulating = computed(() => simulatedRoles.value.length > 0)

/** Replace the simulated set, dropping roles that cannot be simulated. */
export function setSimulatedRoles(roles: string[]): void {
  simulatedRoles.value = roles.filter((role) =>
    (SIMULATABLE_ROLES as readonly string[]).includes(role),
  )
}

/** Add or remove one simulatable role. */
export function toggleSimulatedRole(role: string): void {
  if (!(SIMULATABLE_ROLES as readonly string[]).includes(role)) return
  setSimulatedRoles(
    simulatedRoles.value.includes(role)
      ? simulatedRoles.value.filter((name) => name !== role)
      : [...simulatedRoles.value, role],
  )
}

/** True while simulating a role set that may not write. */
export function writeBlocked(): boolean {
  return (
    simulating.value &&
    !simulatedRoles.value.some(
      (role) => role === 'auditor' || role === 'coordinator',
    )
  )
}
