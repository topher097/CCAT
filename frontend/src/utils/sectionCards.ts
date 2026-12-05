import { statusLabel } from './format'
import { STATUSES } from './status'

/** The per-entity counts `GET /overview` reports. */
export type EntityCounts = {
  total?: number
  by_status?: Record<string, number>
  ignored?: number
  orphans?: number
  raw_missing?: number
  pending_ai?: number
  generated?: number
  assigned?: number
}

/** The duplicate group's own status vocabulary. */
const DUPLICATION_STATUSES = ['pending', 'resolved', 'audited']

const SECTIONS = [
  {
    entity: 'child',
    label: 'Children',
    to: '/registry/children',
    statuses: STATUSES,
    unit: 'rows',
  },
  {
    entity: 'family',
    label: 'Families',
    to: '/registry/families',
    statuses: STATUSES,
    unit: 'rows',
  },
  {
    entity: 'sponsor',
    label: 'Sponsors',
    to: '/registry/sponsors',
    statuses: STATUSES,
    unit: 'rows',
  },
  {
    entity: 'duplication',
    label: 'Duplications',
    to: '/registry/duplications',
    statuses: DUPLICATION_STATUSES,
    unit: 'groups',
  },
] as const

export type SectionCard = {
  entity: string
  label: string
  to: string
  total: number
  valid: number
  ignored: number
  validLabel: string
  done: number
  doneLabel: string
  unit: 'rows' | 'groups'
  statuses: { key: string; label: string; count: number }[]
  note: string
}

/** The footnote under a card: the same extras the overview page lists. */
function noteFor(entity: string, entry: EntityCounts | undefined): string {
  if (!entry) return ''
  const byStatus = entry.by_status ?? {}
  if (entity === 'duplication') {
    return [
      `pending ${byStatus.pending ?? 0}`,
      `resolved ${byStatus.resolved ?? 0}`,
      `audited ${byStatus.audited ?? 0}`,
    ].join(' · ')
  }
  const parts = [
    `ignored ${entry.ignored ?? 0}`,
    `orphans ${entry.orphans ?? 0}`,
    `raw missing ${entry.raw_missing ?? 0}`,
  ]
  if (entity === 'child') {
    parts.push(
      `pending AI ${entry.pending_ai ?? 0}`,
      `sheets generated ${entry.generated ?? 0}`,
    )
  } else {
    parts.push(`assigned ${entry.assigned ?? 0}`)
  }
  return parts.join(' · ')
}

/** One card per audit section, in the order the sections are audited. */
export function sectionCards(
  entities: Record<string, EntityCounts | undefined>,
): SectionCard[] {
  return SECTIONS.map((section) => {
    const entry = entities[section.entity]
    const byStatus = entry?.by_status ?? {}
    const total = entry?.total ?? 0
    const duplication = section.entity === 'duplication'
    return {
      entity: section.entity,
      label: section.label,
      to: section.to,
      total,
      // Rows not flagged ignore; duplications have no ignore concept.
      valid: total - (duplication ? 0 : (entry?.ignored ?? 0)),
      ignored: duplication ? 0 : (entry?.ignored ?? 0),
      validLabel: `valid ${section.unit}`,
      // Duplication groups are done once resolved or audited; only pending
      // remains to work through.
      done: duplication
        ? (byStatus.resolved ?? 0) + (byStatus.audited ?? 0)
        : (byStatus.audited ?? 0),
      doneLabel: duplication ? 'done' : 'audited',
      unit: section.unit,
      statuses: section.statuses.map((key) => ({
        key,
        label: statusLabel(key),
        count: byStatus[key] ?? 0,
      })),
      note: noteFor(section.entity, entry),
    }
  })
}
