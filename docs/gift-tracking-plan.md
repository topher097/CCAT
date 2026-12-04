# Gift tracking — implementation plan

Status: implementing on branch `feature/gift-tracking` (branched from `main`).
This document is both the design note and the progress tracker. Tick a box
only when its verification has run.

## 1. Goal

Add a `/gift-tracking` page to the SPA that tracks the last mile of the
Christmas drive per family:

- A searchable, sortable list of compact family cards built from live
  family data (family/contact details, pickup location, sponsor and angel
  IDs, child count, call log, pickup date, ID confirmation).
- A per-row popup with the family's children (name, DOB, age at Christmas,
  matched sponsor or unassigned) and the editable gift workflow:
  dropped off, checked/ready for dispersal, picked up, ID confirmation,
  and additional call-log entries.
- Two new overview cards showing three states: dropped off, ready, picked
  up.

Visibility: every authenticated role (`read_only` and above).
Mutation: `coordinator` and `admin` only, enforced in both the API and the
UI. Every other role sees the read-only popup plus a "contact the admin for
coordinator role" disclaimer.

## 2. Decisions (user-confirmed)

| Topic | Decision |
| --- | --- |
| Pickup grain | One family-level pickup date/time (matches the table column). |
| Calls | Append-only call log: each entry has contact (`primary`/`secondary`), date, optional time, author and timestamp. Existing entries are immutable; new entries are staged in the popup and appended on save. |
| Search | Mirror the Registry: server-side `q` with `db_audit.matches_query` (substring + `difflib` fuzzy fallback) plus the basic Registry filters. |
| Disclaimer | Shown to every role lacking `coordinator`/`admin` (so `read_only` and `auditor`). |
| Overview cards | Show three states: dropped off, checked/ready, picked up. |

## 3. Data model

Three new tables, all keyed by season. Dates are stored as portable `Text`
(`YYYY-MM-DD`) and times as `HH:MM` (nullable) because a manually entered
timestamp may not know the time of day. Validation lives in the service.

### `gift_tracking_family`

| Column | Type | Notes |
| --- | --- | --- |
| `season_id` | Integer FK `seasons.id` | PK with `family_id`. |
| `family_id` | BigInteger | PK with `season_id`. |
| `id_confirmation` | Boolean, not null, default false | Primary or secondary ID checked. |
| `pickup_date` | Text nullable | `YYYY-MM-DD`. |
| `pickup_time` | Text nullable | `HH:MM`; null means time unknown. |
| `row_version` + attribution/timestamps | `RowVersionMixin` | Optimistic concurrency and audit trail. |

### `gift_tracking_child`

| Column | Type | Notes |
| --- | --- | --- |
| `season_id` | Integer FK | PK with `zite_record_id`. |
| `zite_record_id` | Text | PK with `season_id`; the final child key. |
| `family_id` | BigInteger | Denormalized for per-family reads; no FK (house convention). |
| `dropped_off_date` / `dropped_off_time` | Text nullable | Sponsor gift dropped off. |
| `ready_date` / `ready_time` | Text nullable | Checked and ready for dispersal. |
| `row_version` + attribution/timestamps | `RowVersionMixin` | Written with the family-level save. |

`Index ("season_id", "family_id")`.

### `gift_tracking_calls`

| Column | Type | Notes |
| --- | --- | --- |
| `id` | Integer PK | Auto-increment. |
| `season_id` | Integer FK | |
| `family_id` | BigInteger | |
| `contact` | Text not null | `primary` or `secondary`. |
| `called_date` | Text not null | `YYYY-MM-DD`. |
| `called_time` | Text nullable | `HH:MM`. |
| `created_by` / `created_by_id` / `created_at` | attribution | Append-only entries. |

`Index ("season_id", "family_id")`.

Migration: `alembic/versions/20261203_0019_gift_tracking.py` (revises
`20261203_0018`, idempotent create-table guard like the phone-check
migration).

## 4. Derived list fields

The cards are built from live `final_*` data plus the new tracking rows:

| Field | Source |
| --- | --- |
| Family ID | `final_family.family_id` |
| Primary First/Last Name | `final_family.first_name`, `last_name` |
| Primary Email / Phone | `final_family.primary_email`, `phone` |
| Secondary Name | `secondary_first_name + secondary_last_name` |
| Secondary Email / Phone | `final_family.secondary_email`, `secondary_phone` |
| Pickup Location | `final_family.gift_pickup_location` |
| Sponsor IDs | distinct non-null `final_child.assigned_sponsor_id` for the family's non-ignored children, sorted |
| Assigned Angel IDs | non-ignored children's `angel_id`, sorted, each with a `dropped_off` flag from `gift_tracking_child.dropped_off_date` |
| Num Children | count of non-ignored children (same rule as `family_child_counts`) |
| Dates Called | `gift_tracking_calls` rows, ordered by date/time |
| Date Pickup | `gift_tracking_family.pickup_date/time` |
| ID Confirmation | `gift_tracking_family.id_confirmation` |

Validation badges: reuse `repo.email_statuses()` / `repo.phone_statuses()`
and the existing `CheckInfoPopup` (`GET /diagnostics/checks/family/{id}`)
for the deeper popup.

## 5. API

All paths are under `/api/v1/seasons/{season}`.

| Method | Path | Auth | Notes |
| --- | --- | --- | --- |
| GET | `/gift-tracking` | any authenticated | Paginated list; `q`, `page`, `page_size`, `status`, `ignore`, `sponsored`, `location`, `drop_off`, `ready`, `pickup`, `sort`, `order`. Defaults: `family_id` ascending. |
| GET | `/gift-tracking/{family_id}` | any authenticated | Family row + children + calls. 404 for an unknown family. |
| PATCH | `/gift-tracking/{family_id}` | `coordinator`/`admin` + CSRF | Partial save; `If-Match: <row_version>` required (`0` creates). Returns the fresh detail. |

`Overview` gains a `gift_tracking` object:
`children_total`, `children_dropped_off`, `children_ready`,
`children_picked_up`, `families_total`, `families_picked_up`.

PATCH payload (all fields optional; omitted = unchanged, explicit null =
clear):

```json
{
  "id_confirmation": true,
  "pickup_date": "2026-12-18",
  "pickup_time": "14:30",
  "children": [
    {
      "zite_record_id": "rec_child_1",
      "dropped_off_date": "2026-12-10",
      "dropped_off_time": null,
      "ready_date": "2026-12-12",
      "ready_time": "09:00"
    }
  ],
  "new_calls": [
    {"contact": "primary", "date": "2026-12-05", "time": "18:15"}
  ]
}
```

The table's ID-confirmation toggle uses the same endpoint with only
`id_confirmation` + `If-Match`.

## 6. Frontend

- Router: `/gift-tracking`, name `gift-tracking`, `GiftTrackingView`,
  title `Gift Tracking`, `wide: true`.
- Nav: `Gift Tracking` between Dispatch and Stats (visible to every
  authenticated role).
- `frontend/src/api/gift-tracking.ts`: typed helpers over the generated
  schema.
- View: search input, filter chips (status, ignore, sponsored, pickup
  location, drop-off, ready, pickup), sort controls, compact card list,
  pagination, card click opens the popup.
- Cards: all list fields in a compact grid, small gap between cards, a
  clear hover/focus affordance that the card is clickable.
- Indicators: every email/phone value renders its `checkClass`/
  `checkLabel` badge directly underneath the value, left-aligned; the
  badge opens `CheckInfoPopup`.
- Angel IDs: each chip is green when that child's gift is dropped off and
  red when it is not (`assigned_angels[].dropped_off`).
- Sponsor IDs as comma-separated links; calls as formatted entries;
  pickup date/time; ID-confirmation toggle (interactive only for
  coordinators/admins).
- Sorting: every column is selectable ascending/descending; the initial
  sort is Family ID ascending.
- Popup (`GiftTrackingModal.vue`):
  - Read-only disclaimer for non-coordinator/admin.
  - Family header + validation badges.
  - Children table: name, DOB, age at Christmas, sponsor or
    `unassigned`, dropped-off / ready inputs.
  - Family-level pickup date/time, ID confirmation.
  - Call log list + add-entry form (contact, date, time).
  - Every date field: date input + optional time input + `Now` button
    (sets date and time to the browser's current local value).
  - Save button + dirty tracking. Closing with unsaved edits raises
    `ConfirmDialog` with Save / Discard / Cancel. `Esc` and backdrop
    clicks follow the same path.
  - Version conflict (412): show the server's fresh state and let the
    user reload/reapply.
- Overview: two cards (Drop off, Pickup) fed by `overview.gift_tracking`.

## 7. Phases and progress

### Phase 1 — schema and persistence

- [x] Add `GiftTrackingFamily`, `GiftTrackingChild`, `GiftTrackingCall`
      models to `src/ccat/db/models.py`.
- [x] Add Alembic revision `20261203_0019_gift_tracking.py` (temp-DB
      migration inspected: all three tables and columns present).
- [x] Repository methods: read state, save family/child state with
      `If-Match`, append calls (ad-hoc save/read/stale check passed).
- [x] Service `src/ccat/services/gift_tracking.py`: list/detail/save,
      validation, overview counts, name/status enrichment.
- [x] Run migration + a focused repository/service test (temp-DB
      migration and ad-hoc repository save/read/stale check).

### Phase 2 — API contract

- [x] DTOs in `src/ccat/api/dto.py`; add `gift_tracking` to `Overview`.
- [x] Route module `src/ccat/api/routes/gift_tracking.py`; register it in
      `src/ccat/api/__init__.py`.
- [x] Overview route computes the gift-tracking counts.
- [x] Regenerate `frontend/openapi.json` and `frontend/src/api/schema.d.ts`.
- [x] RBAC + CRUD Python tests (`test/test_gift_tracking.py`, 5 passed).

### Phase 3 — frontend

- [x] API helper module.
- [x] `GiftTrackingView.vue` (search, filters, table, pagination).
- [x] `GiftTrackingModal.vue` (children, dates, call log, dirty guard,
      disclaimer).
- [x] Router + nav entries.
- [x] Home overview cards.
- [x] Frontend unit tests (`frontend/test/gift-tracking.test.ts`, 5 tests).

### Phase 4 — verification and polish

- [x] `pre-commit run ruff-format --all-files` (passed)
- [x] `pre-commit run ruff --all-files` (passed)
- [x] `pre-commit run ty --all-files` (passed)
- [x] `.venv/bin/python -m pytest` (1120 passed)
- [x] `cd frontend && npm run build` (passed)
- [x] `cd frontend && npx vitest run` (350 passed)
- [x] Confirm `frontend/openapi.json` matches the app after the change
      (regeneration was byte-identical).
- [x] Update this checklist and record any deliberate limitations.

## 7b. Follow-up — pickup-location filter

- [x] `location` query param (`any` / `hancock` / `calumet`) on the list
      endpoint, using `canonical_location` against `cfg.location_groups`.
- [x] Pickup-location select in the view (any / Hancock / Calumet).
- [x] Backend filter test and frontend query test.

## 7c. UI refinement — cards, indicators, angel status, sorting

- [x] Stack every email/phone validation badge directly under its value,
      left-aligned, instead of beside it.
- [x] Return `assigned_angels` (`angel_id` + `dropped_off`) from the list
      and detail rows; render each angel as a chip, green when dropped
      off and red when not.
- [x] Replace the table with a compact card list; small gap between cards;
      card hover/focus shows the click affordance.
- [x] Add a sort control covering every column, ascending/descending;
      default `family_id` ascending.
- [x] Backend: `sort`/`order` list params, validated; `assigned_angels`
      DTO + service derivation.
- [x] Frontend: card layout, stacked badges, angel chips, sort controls.
- [x] Update backend/frontend tests and regenerate the OpenAPI contract
      (13 Python gift tests, 351 frontend tests).
- [ ] Run the full Python/frontend gates and commit.

## 8. Deliberate limits

- Call log entries are append-only: a saved call cannot be edited or
  deleted (the UI can remove a staged, unsaved entry before saving).
- One optimistic version per family tracking row. Two coordinators editing
  the same family concurrently resolve through the 412 rebase path; the
  later save wins only after reloading.
- Family pickup is one timestamp for the whole family, as confirmed.
- The table is server-paginated; the search follows the Registry's
  substring + `difflib` fallback rather than loading every row into the
  browser.
