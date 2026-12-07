# frontend/src/utils/

## Responsibility

Pure helper modules used across the SPA.

## Design

- `conflict.ts` — row_version conflict handling helpers.
- `diff.ts` — field-level diffs for entity editors.
- `format.ts` — display formatting (dates, phones, names, status labels).
- `sectionCards.ts` — builds the overview/audit section cards from
  `GET /overview` entity counts (`EntityCounts`). One card per audited section
  (child, family, sponsor, duplication) in audit order: total, valid rows
  (total minus ignored; duplications have no ignore), done count (audited rows,
  or resolved+audited groups for duplications), per-status counts and a
  footnote of extras (ignored/orphans/raw missing, plus child pending-AI/sheets
  or family/sponsor assigned). Exports `sectionCards` and `SectionCard`.
- `specialNeeds.ts` — special-needs value/label helpers (mirrors domain `SPECIAL_NEEDS_LABEL`).
- `sponsor.ts`, `status.ts` — sponsor display and audit-status presentation helpers.

## Flow

Imported by views/components; no side effects, no API calls. `sectionCards`
consumes `format.statusLabel` and `status.STATUSES`; callers pass overview
counts in and render the returned card array.

## Integration

Siblings: `components/EntityEditor.vue`, audit views, dispatch/registry tables.
`sectionCards` is consumed by `views/HomeView.vue` and
`views/AuditLandingView.vue`; related count types live with it, not in `api/`.
