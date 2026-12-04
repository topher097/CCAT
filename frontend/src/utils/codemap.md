# frontend/src/utils/

## Responsibility

Pure helper modules used across the SPA.

## Design

- `conflict.ts` — row_version conflict handling helpers.
- `diff.ts` — field-level diffs for entity editors.
- `format.ts` — display formatting (dates, phones, names).
- `specialNeeds.ts` — special-needs value/label helpers (mirrors domain `SPECIAL_NEEDS_LABEL`).
- `sponsor.ts`, `status.ts` — sponsor display and audit-status presentation helpers.

## Flow

Imported by views/components; no side effects, no API calls.

## Integration

Siblings: `components/EntityEditor.vue`, audit views, dispatch/registry tables.
