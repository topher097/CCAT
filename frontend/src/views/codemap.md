# frontend/src/views/

## Responsibility

Route-level pages: overview, login, pipeline (acquire/screen/match), registry (sponsors/families/children/duplications lists + details), jobs, dispatch, gift tracking, stats, audit landing, database console, and admin.

## Design

One component per named route in `router/index.ts`.

- `HomeView` — season overview: entity count cards, diagnostics, dispatch artifacts, gift drop-off/pickup, stats charts.
- `LoginView` — credentials form.
- `AuditLandingView` — registry landing: cross-entity search (status, location, size, sponsored, ignore) + per-entity nav cards, embeds `PipelineRunForm`.
- `AuditListView` — shared list for sponsors/families/children; `SponsorDetailView`, `FamilyDetailView`, `ChildDetailView` wrap it for one entity. `ChildDetailView` also shows a sponsor card; `ChildDetailView`/`FamilyDetailView` offer a role-gated "Unmatch from sponsor" action (`useChildUnmatch`) with a dangerous `ConfirmDialog`.
- `DuplicationListView`/`DuplicationDetailView` — pending/audited duplication groups; detail compares submissions per field, picks survivors, two-mode resolve (keep vs drop values), contested-angel handling, mark audited/resolved.
- `MatchView` — manual family→sponsor placement: filtered pool (assignment, hold, gender, age, needs, location, info sheet), sponsor picker, reassign/release/hold dialogs; also runs the automatic matcher and shows its last report.
- `DispatchView` — packet dispatch board: generation bar, sponsor table, rescind/undispatch, per-sponsor email modal with draft edit/regenerate/send.
- `GiftTrackingView` (+ `GiftTrackingModal`), `JobsListView`/`JobDetailView`, `StatsView`, `ClarifyListView`/`ClarifyDetailView`, `DatabaseView` (db console), `AdminView` (users + create/edit/deactivate, role permission matrix), `StubView` (placeholder routes).

## Flow

Route mount → store action (`stores/session`, `overview`, ...) → `api/*` call → view state → child components (EntityEditor, cards, charts, dialogs) render → user actions round-trip through stores or direct API calls, with errors/notices kept in local refs.

## Integration

Registered in `router/index.ts`; compose `components/*` (AuditNavCard, PipelineRunForm, DispatchSponsorTable, DispatchGenerationBar, SponsorEmailModal, ConfirmDialog, PopupFrame), `composables/*` (useAuditNav, useDirtyGuard, useJobPopup), `utils/*` (sectionCards, status, format, sponsor). Settings pages live in `views/settings/` (own map).
