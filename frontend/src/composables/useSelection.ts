/** Selection bookkeeping for the manual matcher: sets, card facts and versions. */

import { ref } from 'vue'

import type {
  ManualMatchChildCard,
  ManualMatchFamilyCard,
} from '../api/manual-match'

export type ChildInfo = {
  family_id: number | null
  row_version: number
  name: string
  age: number | null
  gender: string | null
  status: string | null
  generated_info_sheet: boolean
  sponsor_id: number | null
}

export type FamilyInfo = {
  row_version: number
  child_ids: string[]
  selectable_ids: string[]
  gift_pickup_location: string | null
}

function childInfoOf(
  child: ManualMatchChildCard,
  familyId: number | null,
): ChildInfo {
  return {
    family_id: familyId,
    row_version: child.row_version,
    name: child.first_name ?? 'Unnamed child',
    age: child.age_at_xmas ?? null,
    gender: child.gender ?? null,
    status: child.status ?? null,
    generated_info_sheet: child.generated_info_sheet,
    sponsor_id: child.assigned_sponsor_id ?? null,
  }
}

export function useSelection() {
  const selection = ref<Set<string>>(new Set())
  const wholeFamilies = ref<Set<number>>(new Set())
  /** Versions of everything the selection touches, so it survives paging. */
  const childInfo = ref<Map<string, ChildInfo>>(new Map())
  const familyInfo = ref<Map<number, FamilyInfo>>(new Map())

  /** Remember versions and child facts so the selection survives paging. */
  function rememberCards(cards: ManualMatchFamilyCard[]): void {
    const children = new Map(childInfo.value)
    const families = new Map(familyInfo.value)
    for (const card of cards) {
      const cardChildren = card.children ?? []
      families.set(card.family_id, {
        row_version: card.row_version,
        child_ids: cardChildren.map((child) => child.zite_record_id),
        selectable_ids: cardChildren
          .filter((child) => child.selectable)
          .map((child) => child.zite_record_id),
        gift_pickup_location: card.gift_pickup_location ?? null,
      })
      for (const child of cardChildren) {
        children.set(child.zite_record_id, childInfoOf(child, card.family_id))
      }
    }
    childInfo.value = children
    familyInfo.value = families
  }

  /** Selection handlers: the set is replaced so the children re-render. */
  function toggleChild(id: string): void {
    const next = new Set(selection.value)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    const whole = new Set(wholeFamilies.value)
    const familyId = childInfo.value.get(id)?.family_id
    if (familyId !== null && familyId !== undefined) whole.delete(familyId)
    wholeFamilies.value = whole
    selection.value = next
  }

  function selectFamily(familyId: number): void {
    const family = familyInfo.value.get(familyId)
    if (!family || family.selectable_ids.length === 0) return
    const next = new Set(selection.value)
    for (const id of family.selectable_ids) next.add(id)
    const whole = new Set(wholeFamilies.value)
    whole.add(familyId)
    wholeFamilies.value = whole
    selection.value = next
  }

  function clearSelection(): void {
    selection.value = new Set()
    wholeFamilies.value = new Set()
  }

  /** Versions for the selected children and whole families, plus the sponsor. */
  function expectedVersions(
    sponsorId: number | null,
    sponsorRowVersion?: number | null,
  ): Record<string, number> {
    const versions: Record<string, number> = {}
    for (const id of selection.value) {
      const info = childInfo.value.get(id)
      if (info) versions[`child:${id}`] = info.row_version
    }
    for (const familyId of wholeFamilies.value) {
      const family = familyInfo.value.get(familyId)
      if (family) versions[`family:${familyId}`] = family.row_version
    }
    if (sponsorId !== null && sponsorRowVersion !== null && sponsorRowVersion !== undefined) {
      versions[`sponsor:${sponsorId}`] = sponsorRowVersion
    }
    return versions
  }

  return {
    selection,
    wholeFamilies,
    childInfo,
    familyInfo,
    rememberCards,
    toggleChild,
    selectFamily,
    clearSelection,
    expectedVersions,
  }
}
