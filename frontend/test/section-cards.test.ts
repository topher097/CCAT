import { describe, expect, it } from 'vitest'

import { sectionCards } from '../src/utils/sectionCards'

describe('section card derivation', () => {
  it('subtracts ignored rows and labels duplications in groups', () => {
    const cards = sectionCards({
      child: {
        total: 10,
        by_status: { audited: 5 },
        ignored: 1,
        orphans: 2,
        pending_ai: 3,
        generated: 1,
      },
      duplication: {
        total: 4,
        by_status: { pending: 1, resolved: 2, audited: 1 },
      },
    })

    const [child, , , duplication] = cards
    expect(child!.valid).toBe(9)
    expect(child!.ignored).toBe(1)
    expect(child!.validLabel).toBe('valid rows')
    expect(child!.done).toBe(5)
    expect(child!.note).toBe(
      'ignored 1 · orphans 2 · raw missing 0 · pending AI 3 · sheets generated 1',
    )

    expect(duplication!.valid).toBe(4)
    expect(duplication!.ignored).toBe(0)
    expect(duplication!.validLabel).toBe('valid groups')
    expect(duplication!.unit).toBe('groups')
    expect(duplication!.done).toBe(3)
    expect(duplication!.note).toBe('pending 1 · resolved 2 · audited 1')
  })

  it('falls back to zeroes for an entity with no counts', () => {
    const card = sectionCards({})[0]!
    expect(card.total).toBe(0)
    expect(card.valid).toBe(0)
    expect(card.note).toBe('')
  })
})
