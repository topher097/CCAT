# frontend/src/composables/

## Responsibility

Reusable composition functions shared across views/components.

## Design

- `useAuditNav.ts` — audit/registry navigation state (prev/next row movement).
- `useAutoAdvance.ts` — auto-advance to next item after an action.
- `useDirtyGuard.ts` — unsaved-changes guard (confirm before leaving with dirty editor state).
- `useJobPopup.ts` — job progress popup wiring against the jobs API/polling.

## Flow

View/component imports composable → reactive state + handlers returned → UI binds to them.

## Integration

Consumed by views (audit lists/details, job pages); call into `stores/*` and `api/*` modules.
