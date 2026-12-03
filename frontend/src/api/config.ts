/** Pipeline configuration API (admin only). */

import { api } from './client'
import type { JsonObject } from './client'

export type ConfigEnvelope = {
  path: string | null
  config: JsonObject
  row_version: number
}

/** Save body: the whole tree plus the version it was loaded at. */
export type ConfigSaveBody = {
  config: JsonObject
  row_version: number
}

/** GET the active pipeline configuration. */
export function getConfig(): Promise<ConfigEnvelope> {
  return api.get<ConfigEnvelope>('/api/v1/config')
}

/** PUT the whole configuration tree, guarded by `rowVersion`. */
export function saveConfig(
  config: JsonObject,
  rowVersion: number,
): Promise<ConfigEnvelope> {
  const body: ConfigSaveBody = { config, row_version: rowVersion }
  return api.put<ConfigEnvelope>('/api/v1/config', body)
}
