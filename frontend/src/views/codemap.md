# frontend/src/views/

## Responsibility

Route-level pages: overview, login, pipeline (acquire/screen/match), registry (sponsors/families/children/duplications lists + details), jobs, dispatch, gift tracking, stats, audit landing, database console, and admin.

## Design

One component per named route in `router/index.ts`. `HomeView` (overview), `LoginView`, `AuditLandingView`/`AuditListView` (shared list for sponsors/families/children), `SponsorDetailView`, `FamilyDetailView`, `ChildDetailView`, `DuplicationListView`/`DuplicationDetailView`, `MatchView`, `DispatchView`, `GiftTrackingView` (+ `GiftTrackingModal`), `JobsListView`/`JobDetailView`, `StatsView`, `ClarifyListView`/`ClarifyDetailView`, `DatabaseView` (db console), `AdminView`, `StubView` (placeholder routes).

## Flow

Route mount → store action (`stores/session`, `overview`, ...) → `api/*` call → view state → child components (EntityEditor, cards, charts) render → user actions round-trip through stores.

## Integration

Registered in `router/index.ts`; compose `components/*`, `composables/*` (useAuditNav, useDirtyGuard, useJobPopup), `utils/*`. Settings pages live in `views/settings/` (own map).
