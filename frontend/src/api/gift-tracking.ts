/**
 * Gift tracking endpoint helpers.
 *
 * DTOs are the generated OpenAPI schema types (`Schemas['GiftTracking…']`);
 * only the query-parameter shapes are local.
 */

import { api, type Schemas } from './client'

export type GiftCallView = Schemas['GiftCallView']
export type GiftTrackingChildView = Schemas['GiftTrackingChildView']
export type GiftTrackingListRow = Schemas['GiftTrackingListRow']
export type GiftTrackingListPage = Schemas['GiftTrackingListPage']
export type GiftTrackingDetail = Schemas['GiftTrackingDetail']
export type GiftTrackingChildPatch = Schemas['GiftTrackingChildPatch']
export type GiftTrackingNewCall = Schemas['GiftCallCreate']
export type GiftTrackingPatch = Schemas['GiftTrackingPatch']
export type GiftTrackingOverview = Schemas['GiftTrackingOverview']

export type GiftTrackingProgress = 'done' | 'pending'

export type GiftTrackingListParams = {
  q?: string
  page?: number
  page_size?: number
  status?: string | null
  ignore?: boolean | null
  sponsored?: boolean | null
  drop_off?: GiftTrackingProgress | null
  ready?: GiftTrackingProgress | null
  pickup?: GiftTrackingProgress | null
  location?: string | null
  sort?: string
  order?: 'asc' | 'desc'
}

/** Season name -> URL-safe path segment. */
function seasonPath(season: string): string {
  return encodeURIComponent(season)
}

/** GET one server-paginated gift tracking page. */
export function listGiftTracking(
  season: string,
  params: GiftTrackingListParams = {},
): Promise<GiftTrackingListPage> {
  const query = new URLSearchParams()
  if (params.page !== undefined) query.set('page', String(params.page))
  if (params.page_size !== undefined)
    query.set('page_size', String(params.page_size))
  if (params.q) query.set('q', params.q)
  if (params.status && params.status !== 'all')
    query.set('status', params.status)
  if (params.location && params.location !== 'any')
    query.set('location', params.location)
  for (const name of ['ignore', 'sponsored'] as const) {
    const value = params[name]
    if (value !== undefined && value !== null)
      query.set(name, value ? 'true' : 'false')
  }
  for (const name of ['drop_off', 'ready', 'pickup'] as const) {
    const value = params[name]
    if (value) query.set(name, value)
  }
  // Always send the sort state; the server defaults to family_id asc.
  query.set('sort', params.sort ?? 'family_id')
  query.set('order', params.order ?? 'asc')
  const suffix = query.size ? `?${query.toString()}` : ''
  return api.get(
    `/api/v1/seasons/${seasonPath(season)}/gift-tracking${suffix}`,
  )
}

/** GET one family's gift tracking detail. */
export function getGiftTracking(
  season: string,
  familyId: number,
): Promise<GiftTrackingDetail> {
  return api.get(
    `/api/v1/seasons/${seasonPath(season)}/gift-tracking/${encodeURIComponent(String(familyId))}`,
  )
}

/** PATCH touched fields, guarded by If-Match = row_version. */
export function patchGiftTracking(
  season: string,
  familyId: number,
  patch: GiftTrackingPatch,
  rowVersion: number,
): Promise<GiftTrackingDetail> {
  return api.patch<GiftTrackingDetail>(
    `/api/v1/seasons/${seasonPath(season)}/gift-tracking/${encodeURIComponent(String(familyId))}`,
    patch,
    { 'If-Match': String(rowVersion) },
  )
}
