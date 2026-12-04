# Registry & stats improvements plan

Branch: `registry-stats-improvements` (from `main`).

## Changes

### 1. Registry route rename

The Registry landing page lives at `/audit` (route name `audit`,
`AuditLandingView`). The URL should match the page title.

- `frontend/src/router/index.ts`: landing path `/audit` → `/registry`,
  name `audit` → `registry`; keep `/audit` as a redirect to
  `/registry` (bookmarks), like the existing `/acquire`/`/screen`
  redirects.
- Update every internal link that points at the landing page:
  `App.vue` nav (`/registry`), `AuditLandingView.vue` back-link, the
  overview/duplication cards' `RouterLink`, and any
  `router.push` call sites.
- Whole tree: sub-routes become `/registry/sponsors`,
  `/registry/families`, `/registry/children`,
  `/registry/duplications` (detail routes too); a catch-all
  `/audit/:rest(.*)*` redirect preserves old URLs and queries.
  Router paths only — `/api/v1/...` request URLs and the
  `api/audit.ts` helper file name stay untouched.

Validation: frontend unit tests + grep for `'/audit'` exact-path
references; redirect keeps old links working.

### 2. Admin role simulation

Admin-only, top bar, next to "Log out" (`App.vue` header).

- `stores/session.ts`: add a `simulatedRoles` ref (array subset of
  `read_only` / `auditor` / `coordinator`, default empty).
  `hasRole()` considers `simulatedRoles` **instead of** real roles when
  the simulation is non-empty; `roles` display keeps showing the real
  roles (with a "simulating" marker in the header).
- `App.vue`: a details/summary dropdown with three checkboxes, visible
  only when `session.hasRole('admin')` against the **real** roles.
  Memory only — clears on reload/logout.
- Known limit: server still enforces real permissions; simulation only
  changes what the UI shows/allows.
- Write guard (user-confirmed): while the simulation excludes write
  roles, write requests are blocked client-side before they reach the
  server (exempt `/api/v1/auth/*`); a "simulating" marker shows in the
  header.

Validation: frontend unit test on `hasRole` simulation semantics + an
`App.vue` render test for admin-only visibility.

### 3. Duplication progress tracker

Registry landing cards (`AuditNavCard` via `AuditLandingView.cards`)
count `done = byStatus.audited` with label "audited". For the
duplication card, done must be `resolved + audited` — only `pending`
is not done.

- `AuditLandingView.vue`: duplication card gets
  `done: (resolved ?? 0) + (audited ?? 0)`, `doneLabel: 'resolved/' + 'audited'`
  (label wording: "done").
- Overview page duplication footnote stays as-is (it lists raw counts,
  not a tracker).

Validation: frontend unit test for the card computation.

### 4. Overview statistics plots

All four changes touch the shared stats payload and `StatsCharts.vue`.
Backend: `src/ccat/services/db_stats.py` (`_stats_payload`),
`src/ccat/api/dto.py` (`StatsData` + new sub-DTOs); then
`frontend/src/api/statsData.ts` types and `frontend/src/components/StatsCharts.vue`.
The HTML/PDF report (`db_stats._compute`, `ccat.stats` figures) is not
touched — only the overview page plots.

- 4a: title "Daily admissions" → "Daily Angel Admissions" (data
  already stacked by Calumet/Hancock/Unknown; unchanged).
- 4b: new "Daily Sponsor Admissions" plot: per day (sponsor `created`
  date), stack the sum of `num_children` (angels wished for) per
  dropoff location. Series order Hancock, Calumet, Walmart, Any
  Location (see open question). Backend adds `sponsor_daily: {days,
  series}` to the stats-data payload; frontend renders a second chart
  reusing the existing daily-chart machinery.
- 4c: gender distribution: each gender bar (Males, Females, Non-binary,
  Unspecified) becomes a stacked bar split by pickup location
  (Calumet/Hancock/Unknown). Backend adds per-location breakdown to
  `genders` (`breakdown: {location: count}`); frontend stacks.
- 4d: age distribution: each age bar stacks Male/Female/Non-Binary
  segments. Backend changes `ages` to `{age, breakdown: {gender_key:
  count}}`; frontend stacks with the location-independent gender
  colors.

Validation: backend pytest for the new payload shapes; frontend vitest
for StatsCharts stacking; regen OpenAPI (`scripts/export_openapi.py`,
`npm run gen:api`).

### 5. Light/dark/system theme, saved per user (added later)

- Backend: `users.theme` column (`light`/`dark`/`system`, NULL =
  system) via Alembic revision; `MeView.theme`; `PATCH
  /api/v1/auth/me` (self-service theme update, authenticated); OpenAPI
  + `schema.d.ts` regen.
- Frontend: theme store (system resolves via
  `prefers-color-scheme` + live listener), selector in the top bar
  next to Log out, `data-theme` on `<html>`, dark overrides in
  `base.css`. Guests get system default with no persistence.

### 6. Age-distribution legend (added later, done directly)

- `StatsCharts.vue`: static legend chips (Male/Female/Non-binary/
  Unspecified with the age palette colors) under the age chart, shown
  only when the bars actually stack. Validated: charts tests 13 pass.

### 7. Hide/disable write controls for read-only users (added later)

- For users whose effective roles include no write capability, every
  button/control that would trigger a write is hidden or disabled —
  especially the audit pages and gift tracking.
- Rule: gate each action by the role the SERVER requires for its
  endpoint (check the backend route), via `session.hasRole(...)` so the
  role simulation re-gates automatically. Hide standalone action
  buttons; disable controls inside editors a read-only user still
  needs to view. Existing admin-gated items stay as-is.
- Lane F sweeps all write affordances (entity editors, duplication
  audit/resolve/unaudit, clarify saves, ignore toggles, gift-tracking
  drop-off/ready/pickup, match/dispatch/jobs actions, email modals).

### 8. Theme rework (added later)

- User report: modes render off, plots wrong in dark, light select
  appears ineffective. Root cause: only base.css globals were themed —
  ~80 scoped light-palette hexes remained; chart components hardcoded
  axis text/tooltip/border colors.
- Lane G (designer): StatsCharts.vue + DailyBarsChart.vue theme-aware
  (axis text = `--muted`, grid/tooltip = `--border`/`--surface`, data
  palette kept fixed except unreadable-on-dark colors).
- Lane H (fixer): sweep all remaining scoped hexes to variables; add
  `--heading` + `--warn-fg` to both :root and dark blocks.
- Re-reconcile: full frontend vitest + build.

- [x] Lane G charts theme-aware (designer) (validated: charts vitest 17 pass, build clean; axis/tooltips var-driven, palette #12324f→#4a86c8 for dark contrast)
- [x] Lane H scoped-style hex sweep (fixer) (validated: full vitest 384 pass, build clean; grep proves zero non-palette hex left in scope; --heading/--warn-fg added to both blocks)
- [x] Re-reconcile (theme rework): frontend vitest 384 passed (exit 0), `npm run build` clean (exit 0)

## Lanes

- Lane A (backend stats): dto.py + db_stats.py payload changes + tests.
- Lane B (frontend stats): statsData.ts + StatsCharts.vue + tests
  (depends on Lane A's shapes; agreed contract up front).
- Lane C (frontend routes/session/dup tracker): items 1–3, disjoint
  files from Lane B except App.vue (Lane B does not touch it).

Reconcile: run full frontend vitest + backend pytest once after all
lanes merge.

## Decisions (user-confirmed)

1. Rename the **whole** `/audit/*` tree to `/registry/*` (sub-routes
   too); keep `/audit` working via a catch-all redirect preserving
   query. API URLs (`/api/v1/…`) and the `api/audit.ts` helper file
   name are untouched.
2. Keep the Walmart series in "Daily Sponsor Admissions" (zero until
   the sponsor dropoff vocabulary adds it).
3. Role simulation: admin-only dropdown next to "Log out"; simulation
   also **guards writes client-side** — when the simulation says
   read-only, write requests are blocked before they reach the server
   (exempt `/api/v1/auth/*`). Memory only.

### Stats payload contract (Lane A implements, Lane B consumes)

- `daily` unchanged (`{days, series:[{label, counts}]}`) — retitled
  "Daily Angel Admissions" in the UI only.
- New `sponsor_daily: {days, series:[{label, counts}]}` — days from
  sponsor `created` dates; each series is a canonical dropoff label;
  counts are the **sum of `num_children`** (angels wished for) of
  sponsors created that day with that dropoff. Labels: `Hancock`,
  `Calumet`, `Walmart`, `Any Location` always present in that order;
  blank/null dropoff and the `any location` alias map to
  `Any Location`; any other observed label appends after. Population
  filter applies like the child chart.
- `genders: [{label, key, count, breakdown: {location_label: count}}]`
  — breakdown keyed by the same canonical child locations
  (Calumet/Hancock/Unknown + extras present).
- `ages: [{age, count, breakdown: {gender_key: count}}]` — gender keys
  `male`/`female`/`non-binary`/`unspecified`.
- DTO: extend `StatsGenderCount` with `breakdown` (default empty),
  `StatsAge` with `breakdown` (default empty), `StatsData` with
  optional `sponsor_daily` (default empty) — OpenAPI export +
  `schema.d.ts` regen required.

## Progress

- [x] Plan written, questions asked
- [x] Lane A backend stats payload (validated: pytest 41 pass, ruff/ty clean)
- [x] Lane B frontend stats charts (validated: vitest 16 pass, vue-tsc clean)
- [x] Lane C routes / role simulation / duplication tracker (validated: vitest 368 pass, build clean)
- [x] Reconcile + full checks: OpenAPI + schema.d.ts regen; backend full suite 1135 passed (exit 0); frontend vitest 369 passed (exit 0); `npm run build` clean (exit 0)
- [x] Lane D backend theme persistence (validated: targeted pytest 21 pass, ruff/ty clean, OpenAPI+schema regen)
- [x] Lane E frontend theme UI + dark CSS (validated: full frontend vitest 376 pass, build clean)
- [x] Lane F read-only UI gating sweep (validated: focused vitest 185 pass + full 383, build clean)
- [x] Gap fix: PipelineRunForm self-gated (coordinator/admin; read-only users see a note, no options/submit); run-forms/screen-flag/stats tests use the `setup` hook to grant roles
- [x] Re-reconcile (theme + gating): frontend vitest 384 passed, `npm run build` clean (vue-tsc exit 0); backend focused sweep `-k "auth or user or alembic or migration or stats"` 63 passed
