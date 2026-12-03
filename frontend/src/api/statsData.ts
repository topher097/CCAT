/** Live stats-report data for the season overview panel. */

import { api } from './client'

export type StatsDailySeries = {
  label: string
  counts: number[]
}

export type StatsDaily = {
  days: string[]
  series: StatsDailySeries[]
}

export type StatsGender = {
  label: string
  /** Key used in table[].genders (lowercase: "male", "female", …). */
  key: string
  count: number
}

export type StatsAge = {
  age: number
  count: number
}

export type StatsTableRow = {
  label: string
  genders: Record<string, number>
  children: number
  families: number
  sponsors: number
  sponsored: number
}

export type StatsData = {
  available: boolean
  reason: string | null
  season: string
  generated: string
  mode: string
  children: number
  families: number
  sponsors: number
  daily: StatsDaily
  genders: StatsGender[]
  ages: StatsAge[]
  table: StatsTableRow[]
}

/** Overview population filter (rows the statistics count). */
export type StatsPopulation = 'valid' | 'audit' | 'all'

/** GET the computed stats-report data for one season (final mode). */
export function fetchStatsData(
  season: string,
  population: StatsPopulation = 'valid',
): Promise<StatsData> {
  return api.get<StatsData>(
    `/api/v1/seasons/${encodeURIComponent(season)}/stats-data?raw=0&population=${population}`,
  )
}
