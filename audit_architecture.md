# CCAT Audit Architecture

> **Historical design record.** The NiceGUI audit application described below
> was removed. The interactive audit editor now lives in the Vue SPA served by
> `ccat serve` (FastAPI); the store/data rules in `src/ccat/audit/store.py`
> survive unchanged.

Historical description of the removed NiceGUI human audit tool and its
persistent-final data layer. This document reflects the implementation as of
its removal; superseded dense-adj and projection descriptions are removed.

## 1. Runtime and Commands (historical)

- CLI (removed): `ccat audit [--config PATH] [--test] [--restart]`.
- `server.run` (removed) optionally discovered/stopped stale audit processes
  (`--restart`), called `store.ensure_final_sheets`, installed global
  `AuditState`, and started NiceGUI at `audit.host:audit.port` (that config
  block is also removed).
- `--test` limited displayed lists to the first stable family/sponsor and its
  children after normal startup reconciliation. It did not reduce writes.
- `scripts/audit_ui_smoke.py` (removed) booted a throwaway redirected workbook
  and requested every page.
- One controlling process owned the workbook writes. Close Excel/LibreOffice
  and other CLI processes before audit runs.

## 2. Persistent Store

`audit/store.py` is a pure polars/pydantic data layer. It defines the full
schemas for `final_sponsor`, `final_family`, and `final_child`; no active
`adj_*` or `*_submissions` sheet exists.

| Entity | Key | One row per |
|---|---|---|
| sponsor | `sponsor_id` | sponsor submission |
| family | `family_id` | stable family identity; duplicate submissions share it |
| child | `zite_record_id` | child submission, including duplicates and letterless extras |

All former dense columns and controls remain:

- Child: source/linkage (`zite_record_id`, `zite_created_at`, `created`,
  `family_id`, `angel_id`, `source`), editable data, `age_at_xmas`,
  `generated_info_sheet`, `screened`, `potential_duplicate`, and controls.
- Family: source/linkage, editable contact/address data, match assignment
  fields, `potential_duplicate`, and controls.
- Sponsor: source/linkage, editable data, computed age bounds, match
  assignment fields, `potential_duplicate`, and controls.
- Common controls: `status`, `ignore`,
  `clarification_notes`, `audited_at`. There is no `audited` Boolean;
  `status == "audited"` is authoritative.

A null data cell means absent; it never means "see raw". Ignored, orphaned,
duplicate, failed-AI, and raw-missing entities stay in their store. Output
eligibility is an explicit reader filter, not storage deletion.

### 2.1 Schema and read guards

- `validate_final_frame` requires the exact full column set and valid
  non-null, unique entity keys.
- `read_final` normalizes booleans/ints/text and fails a projected legacy
  final, an `adj_*` sheet without its final counterpart, a null/duplicate
  key, or a malformed store.
- `build_final_frame` validates before returning the complete typed frame.
- `read_eligible_final` applies the retired projection population:
  non-ignored families/sponsors; non-ignored children with non-null
  `family_id`. Audit UI intentionally reads the unfiltered full stores.
- The store rules survive unchanged; the workbook writes behind them are gone.
  The database commits atomically instead, and the child writes that remain
  (import/export) still receive `xmas`.

## 3. Status Machine

`status_of` compares editable fields with the current baseline. Child
`special_needs` is a control and never counts as an edit. Linkage,
computed fields, assignments, generation markers, and process flags also do
not create an edit.

Precedence:

1. `ignored`
2. `audited`
3. `needs_clarification` when `clarification_notes` is nonblank
4. `in_progress` when an editable field differs
5. `new`

The stored status is persisted on every audit save. Machine diagnostics can
append notes without resetting stored status; the UI computes live detail
state from the baseline.

## 4. Baselines and Groups

Every screen run prepares all raw rows in memory through `ccat.preparation`
and supplies current finals for stable IDs. Audit loads those prepared rows
for comparisons but never recreates a submissions layer.

- Sponsor baseline: current prepared row restricted to linkage/editable
  columns.
- Family baseline: stable family group's current prepared survivor/first
  row; all duplicate submissions are available in `FamilyEntry.submissions`.
- Child baseline: latest-non-null combination of the current duplicate group
  (`created`, then `zite_record_id`), falling back to the prepared row. Each
  submission remains its own final row.
- A final row absent from current raw uses its stored effective values as
  baseline. It remains listed and editable rather than disappearing or being
  reconstructed from another source; it is never merged with a current
  duplicate that merely shares email/name.

Sibling DOB notes derive from the current `dob_conflict_log` / prepared DOB
diagnostics. `merge_anomoly` appends idempotently and never removes existing
text.

## 5. Startup Reconciliation

`ensure_final_sheets` is an append-and-backfill operation under the store
write lock:

1. Read and validate the three full stores.
2. Prepare all current raw rows against those stable identities.
3. Fail only when both prepared raw data and persistent stores are empty;
   schema-valid empty raw sheets are valid with populated finals.
4. Seed only genuinely missing entities using current group baselines,
   default controls, computed fields, and child `screened=False`.
5. New orphan rows get the orphan note and `needs_clarification`.
6. Never refresh existing rows, rewrite assignments, or project finals.
7. Atomically write only stores that actually changed.

A workbook with projected finals, sparse legacy schemas, or malformed keys
fails closed and directs the user to `ccat consolidate-migrate` or
`ccat audit-migrate`, as appropriate.

## 6. Saves and Ownership

`save_child`, `save_family`, and `save_sponsor` share `_save_row`:

1. Reject unknown payload fields.
2. Find the current prepared row by stable key. A raw-missing stored row is
   its own fallback baseline; no unknown-ID failure occurs solely because
   Zite no longer contains it.
3. Acquire `_WRITE_LOCK`; read the complete store; locate the stored row.
4. Start from the stored row, or seed from baseline when genuinely new or
   during ignore/unignore reset.
5. Apply only supplied editable fields; omitted editable fields persist.
6. Follow current prepared linkage and stable child family/angel values.
7. Set supplied controls, stamp `audited_at`, recompute child age or
   sponsor bounds.
8. Preserve module-owned fields from the stored row: child
   `generated_info_sheet`, `screened`, `potential_duplicate`, and the
   child's own assignment columns `assigned_sponsor_id` and
   `assignment_source`; family/sponsor assignment fields and
   `potential_duplicate`.
9. For non-ignored children, merge current sibling-DOB notes.
10. Recompute status against the baseline, upsert by key, validate the full
    store, and atomically write it.

Ignore semantics:

- Ignoring resets ordinary editable values to the baseline and then reduces
  the row to identity, stable family/angel linkage, controls, and module-owned
  values.
- Ignored child `family_id` and `angel_id` deliberately remain stored. They
  reserve generated/assigned angel identity and allow raw-missing unignore;
  output filters continue to exclude the ignored row.
- Module-owned values are deliberately preserved across ignore:
  generation marker, screening marker, duplicate flag, and assignments.
- Unignore reseeds ordinary editable values from the current baseline; prior
  edits are lost only in this explicitly confirmed operation. Stable linkage,
  module-owned fields, and raw-missing baseline isolation survive.
- The row always remains in its final store. Output readers continue to
  exclude it while ignored.

A child with null `family_id` cannot be marked audited. A letterless
duplicate child with a family is not treated as an orphan.

## 7. UI

`pages.py` implements:

- Dashboard with sponsor/family/child status counts.
- Sponsor and family lists with text/status filters.
- Family detail pages with every duplicate submission.
- Sponsor/family/child detail pages with editable fields, diff highlighting,
  status authority (`status == "audited"`), ignore confirmation/unignore
  confirmation, and
  clarification note editing.
- The admin **Settings** tab (`/settings`): the configuration file edited in
  place, one nested group per JSON level, saved back to the file and reloaded
  into the running server (pipeline architecture §3.1).

The full stores intentionally include ignored and orphan rows so correction
workflows work. Listing/dashboard-level test scoping occurs in memory after
loading.

## 8. Migration

### 8.1 Old v1 bootstrap

`ccat audit-migrate --from OLD [--force]` reads the old workbook without
writing it and emits full persistent finals directly in the configured
target. It preserves documented old adjudication/final/control/assignment
behavior and clarification cutover statuses. It does not emit submissions or
adj sheets and refuses active final target content without force.

### 8.2 Full v2 consolidation

`ccat consolidate-migrate --from OLD --output NEW [--force --backup BACKUP]
[--report REPORT]` is the path for workbooks with complete `adj_*` stores.
It copies every field/control/ID as values, retains raw/log/report sheets,
creates a separate output, validates everything, and writes a JSON report.
Input remains hash-verified immutable; force requires a byte-identical
readable workbook backup of the output being replaced; output/report commit
restores the prior output on late failure.

### 8.3 Rollback

Restore the saved old config and workbook. Do not open a persistent-final
workbook with old projection-based code as though its full stores were
projections.

## 9. Tests

Relevant suites include:

- `test_audit_store.py`: schemas/keys, status, groups/baselines, startup
  append behavior, raw-missing retention, saves, ignore/unignore, module
  ownership, output filters, formulas.
- `test_audit_server.py` (removed with the server): restart discovery, startup
  wiring, unavailable raw guidance, no projection behavior.
- `test_audit_migrate.py`: direct persistent bootstrap and immutability.
- `test_persistent_integration.py`: end-to-end append/merge, resume,
  interruption, human/module state, and golden populations.
- `scripts/audit_ui_smoke.py` (removed): rendered every NiceGUI page against a
  disposable workbook.

## 10. Current implementation (2026-11 refactor)

The human audit surface is now the FastAPI + Vue application (`ccat serve`),
not the removed NiceGUI tool. The sections above still describe the
adjudication rules; this section describes how they are exposed.

### 10.1 Runtime

- `ccat serve` starts the FastAPI app under `/api/v1`; the Vue SPA is
  served from the same origin. `ccat worker` runs the durable job loop.
- The legacy `ccat audit` NiceGUI path was removed; the Vue SPA is the only
  editor and the API/worker are DB-only (one active store).
- Authentication is a server-side cookie session (hashed token, HttpOnly,
  SameSite=Strict, CSRF header on mutations). Roles: `read_only`,
  `auditor` (edit/audit), `coordinator` (pipeline), `admin` (users/config).
  The two bootstrap accounts (`cmendres`, `lmboswell`) are development-only
  passwordless identities; dev mode also auto-authenticates every request
  as `cmendres` (admin) so no login is needed locally.

### 10.2 Save semantics

- `PATCH /api/v1/seasons/{season}/{entity}/{key}` takes only the fields the
  user touched. Omitted means unchanged, explicit null clears, a value
  sets. The server derives the final status; a client cannot post an
  arbitrary status string.
- The child's own assignment columns (`assigned_sponsor_id`,
  `assignment_source`) are module-owned: an audit edit never changes them,
  and the audit carries them through unchanged. They are placed by the
  matchers, not by the audit tool.
- Every write carries `If-Match: <row_version>`. A stale version returns
  `412` with the current server row, its version, and the winner's
  `last_updated_by`/`last_updated_at` so the client can review or rebase.
  Nothing is overwritten silently.
- Ignore and unignore are separate, confirmed actions. Ignore keeps the
  identity skeleton and module-owned markers; unignore re-seeds the data
  columns from the raw baseline (existing edits to those rows are lost —
  the same destructive rule the removed NiceGUI tool applied).
- An audited row's values are final. A patch that changes any value on a
  row whose stored status is `audited` is refused with `409 row_audited`,
  and so is ignoring such a row. Undoing the audit (`status: "new"`) is
  the admin-only override (`403 admin_required`): an admin undoes the
  audit, changes the row, then marks it audited again. The rule lives in
  the audit route, not in the save service, so the duplication group's own
  audit still reconciles its member rows through
  `services.db_audit.save_entity_db`.
- "Mark audited" stays reachable whenever the operation is legitimate.
  When the row still carries unsaved edits the SPA asks first: save them
  and mark the row audited in one PATCH, or mark the stored values
  audited without them. The duplication group's "Mark audited" asks the
  same question before it saves the pending decisions.
- `audited_at` is stamped on every save, exactly as before. The human
  audit authority remains `status == "audited"`; there is no replacement
  Boolean and no reuse of the audit timestamp as a generic "last touched"
  marker. `last_updated_by`/`last_updated_at` are the attribution fields.
- Linkage, assignment, screening and generation columns are not writable
  through the audit API; the repository enforces per-module column
  ownership.

### 10.3 Baselines, status and lists

- Baselines are unchanged: family baseline is the survivor/first submission,
  child baseline is the latest-non-null duplicate-group combination with a
  prepared-row fallback, and a raw-missing row supplies its own stored
  values.
- Status precedence is `ignored`, then `audited`, then
  `needs_clarification` (nonblank note), then `in_progress` (editable
  baseline difference), then `new`. Linkage, computed, assignment and
  process fields never make a row "in progress"; child `special_needs` is a
  control, not an editable comparison field.
- Audit lists intentionally include ignored, orphaned and raw-missing rows.
  Counts, filters and the home overview are computed server-side.

### 10.4 Tests

`test/test_audit_store.py` still characterizes the store rules (now backed
by SQLite), `test/test_services.py` the tri-state save service, and
`test/test_api.py` the HTTP contract (role matrix, tri-state PATCH, the
A/B stale-version scenario, ignore/unignore, IDOR and error mapping).

### 10.5 The Duplications section

The Audit tab's **Duplications** section adjudicates the duplicate groups
the last screening run detected. It reads `duplicate_log` (one row per
group member) and shows each group twice over: the raw submission
(`duplicate_log.record`, plus the group's conflicting columns and values)
beside the screened result (the `final_*` row the member landed in).

`src/ccat/services/db_duplications.py` owns the section;
`src/ccat/api/routes/duplications.py` exposes it.

| Route | Purpose |
|---|---|
| `GET /seasons/{season}/duplications` | The group list (paginated, searchable, filterable by entity) |
| `GET /seasons/{season}/duplications/{id}` | One group's raw and screened members |
| `POST /seasons/{season}/duplications/{id}/members/{record_id}` | One confirmed decision |
| `POST /seasons/{season}/duplications/{id}/audit` | Mark the group audited |
| `POST /seasons/{season}/duplications/{id}/children` | A split family's child assignments |

A group id is the SHA-256 of `(sheet, group_key)` truncated to 16 hex
characters, so it survives a new screening run that redetects the group.

The detail page is the child audit page turned sideways: rows are fields,
columns are the raw submissions, and the last column is the group's
current screened row, editable. Every raw column carries the group's two
decisions in its header.

| Column | Contents |
|---|---|
| Field | The field's label and its conflict marker |
| Raw submission (one per member) | The member's verbatim submission value |
| Current (editable) | The surviving entry's screened value; editable, and carried by the group's audit request |

A field **conflicts** when the submissions disagree on it. Matching
values do not conflict, and neither does a field one submission leaves
blank while another fills in. Conflicting rows carry the `diff-changed`
highlight, exactly like the child audit page marks a changed field.

#### 10.5.1 The three states of a submission

Every submission in a group ends in exactly one of three states, and the
auditor's **decisions** decide which:

| state | how a submission gets there | what it means |
|---|---|---|
| **surviving entry** | the auditor leaves it undecided | this submission *is* the entity; the group is audited with it |
| **released** | the auditor marks it *not duplicate* | it is genuinely another entity: it leaves the group, gets its own id, and becomes an ordinary row in the audit with status `new` |
| **discarded** | the auditor marks it *ignore* | the submission is thrown away: its row is reduced to the identity skeleton |

The **surviving entry is the one submission the auditor left undecided**.
The duplicate log's `survivor` flag is the screening run's *suggestion*:
it picks the default `Current (editable)` column and it is badged
`suggested survivor` in the member table, but it is not the authority.
The auditor may discard the flagged survivor; another undecided
submission then survives.

Two decisions are available per member, and every member keeps both —
including the flagged survivor, which may be discarded or released like
any other submission:

- `not_duplicate` — the member is a unique entity. It receives a unique
  id of its own: a child gets the lowest free angel letter in its
  family, a family submission becomes its own family row with a new
  `family_id`, and a sponsor keeps the `sponsor_id` it already owns.
  `potential_duplicate` is cleared.
- `ignore` — the member is ignored, through the ordinary audit ignore
  action (`services.db_audit.ignore_entity_db`), so the destructive
  skeleton reset and the un-ignore reseed are unchanged. A member's
  decision only ever touches a row that member owns **exclusively**: the
  group's shared family row belongs to the surviving entry, so discarding
  one registration records the decision and leaves the family row alone
  (a family is destroyed from the family's own row page, not from here).

Every decision is appended to the `duplication_audit` table (season,
sheet, group key, member, decision, assigned id, actor, timestamp). The
trail is append-only: a re-decision adds a row. The current decision of
a member is its newest trail row.

`final_child.angel_id` is not unique while a group is pending: every
member of a pending child group carries the group's single letter, so the
duplicate is one angel until the audit says otherwise. The family's angel
count and assigned angel lists therefore count distinct letters, and
info-sheet generation writes one sheet per angel. The screening run
assigns the shared letter after its AI commits (`sync_pending_angel_letters`),
because the AI commits carry the prepared (letterless) duplicate rows.

#### 10.5.2 Marking the group audited

A group is `pending` (the number of undecided submissions is not exactly
one), `resolved` (exactly one submission is undecided) or `audited` (the
auditor signed the group off). `pending` and the pre-audit `resolved` are
derived from the decision trail; neither has a state row, so the group is
still open for its audit. Once the group is signed off, the
`duplication_state` table records the final status (season, sheet, group
key, status, audited at and by, reconciled at): `audited` when the audit
carried merged values, `resolved` when it carried none (the Mark resolved
flow). A lone-submission group records `audited`.

**Mark audited** (`POST /duplications/{id}/audit`) takes an optional body:

```json
{ "values": { "first_name": "Marcus" }, "expected_version": 7 }
```

`values` are the surviving entry's reviewed `Current (editable)` values
(canonical DTO names; the route maps them back to the legacy columns) and
`expected_version` is that row's `row_version`. Without `values` the
stored row is finalized as it stands.

While a multi-member group has no recorded state row, the audit request
says which mode the auditor chose:

- **Save and mark audited** — the request carries the merged values (and
  a sponsor pick): they are written onto the surviving row and the group
  records `audited`. The target row must not itself be audited: an
  audited surviving entry is refused with `409 row_audited`, and an
  audited entry whose sponsor packet is dispatched is refused for the
  same reason.
- **Mark resolved** — the request carries no values: the surviving entry
  is finalized as its stored row stands and the group records
  `resolved`, so the resolve-only view persists across reloads and a
  later re-audit refuses carried values with `409`.

Every released entry is signed off on its own audit page. The audit
then, in order:

1. refuses unless exactly one submission is undecided — zero leaves the
   group without a surviving entry ("this group has no surviving entry;
   …"), two or more leave it with more than one ("this group has more
   than one surviving entry; …");
2. closes out the other members — a released member's row status is
   overridden to `new` (it keeps its data and becomes editable again, so
   the auditor signs it off on its own page), a discarded member's own
   row stays `ignored` and untouched (a family group's submissions share
   one row, so a discarded registration has no row of its own);
3. saves the **surviving entry once**, with the carried values and the
   `audited` status in the same save (`services.db_audit.save_entity_db`),
   so the ownership matrix, the `audited_at` stamp and the status
   derivation are unchanged;
4. re-derives the angel columns of every affected family
   (`_refresh_angel_columns`), because the rollup counts only audited
   children and the audit save never touches assignment columns;
5. records the group's state — `audited` when values were carried,
   `resolved` when none were — the flag that says the affected `final_*`
   tables were reconciled with the adjudication.

Each distinct row is saved at most once, so a family group whose
submissions share one family row audits cleanly.

**The group's adjudication outranks a row-level audit.** It sets every
member's status regardless of what that row's status was before: a
released member that was audited on its own goes back to `new`. It does
**not** get to rewrite the values of an already-audited surviving entry:
the audit re-affirms it without values (auditing the same group twice
stays `200`) and refuses a carried value change with `409 row_audited` —
the same code and meaning as the row pages, pointing at the admin
override. The row page's `duplicate_pending` guard is unchanged.

**Undoing a group's audit** (admin-only, `POST /duplications/{id}/unaudit`)
reopens the group regardless of the entry's dispatch state: the entry row
returns to `new`, its values are untouched, and the state row is deleted.
A dispatched packet is a snapshot the system never regenerates, so
dispatch does not freeze the undo; the value-finality guards live on the
audit and row-edit paths.

The group's audit is not one transaction: it is several commits, and the
group state row is written last. A crash halfway leaves a partially
overridden group, which the group's own `audited` flag does not record.

#### 10.5.3 A split family's children

A family submission says nothing about its children: the link is the
child's `primary_email`, resolved once and then frozen, and `family_id`
is not editable. Nothing in the data says which of two same-email
registrations a child belongs to — except the submission times.

The group page therefore attributes each child to the family entry that
was **in force when the child was submitted**: the latest group member
whose submission time is at or before the child's. A child that predates
every member belongs to the first one (the group's earliest
registration). The attribution is a hint that turns the split into a
decision rather than an accident of the email; the auditor still assigns
the children.

When a family group is split, the group page lists the group's children
(`GET /duplications/{id}` → `children`) and the auditor assigns each one
to the surviving family or to the released family
(`POST /duplications/{id}/children` with
`{"assignments": {"<child record id>": <family id>}}`). The server writes
the child's new `family_id`, re-issues its angel letter in that family
(the letter is prefixed with the family id, so a child moved to family 2
becomes `2A`), and re-derives **both** families' rollups. Children the
auditor leaves alone stay with the surviving family, and the page says
so. The duplication module is the only writer of a child's `family_id`
outside preparation, exactly as it already is of a child's `angel_id`.

#### 10.5.4 Assigned Angel ID conflicts

A sponsor's `prior_assigned_angel_ids` (the Zite "Assigned Angel ID
Code") is the list of children the sponsor claims. Two sponsors can
claim the same angel id: the program runs generic Walmart sponsors that
hold the angel ids allocated to a store, and a person who signs up at
that store claims the same id to take the slot over.

The screening run detects the contest deterministically
(`preparation.detect_sponsor_claim_contests`, called from
`prepare_rows` once the children carry their angel ids). The claims are
grouped by angel id; an angel id claimed by two or more sponsors makes a
group, unless every claimant shares one email (the same person twice,
which the email duplicate group already owns). A claim on an angel id no
child has is not a contest; the matcher drops those with a warning.

The contest is written to the same `duplicate_log` the section already
reads, under the sheet label `sponsor_angel_claims` and the group key
being the contested angel id. The sheet label is the group's **kind**:

| kind | sheet | what it is |
|---|---|---|
| `duplicate_submission` | `child_submissions`, `family_submissions`, `sponsor_submissions` | two submissions of the same person, found by email or name |
| `angel_claim_conflict` | `sponsor_angel_claims` | two sponsors claiming the same child |

Both kinds resolve through the same decisions. The group key of a
contest is the angel id, so the list shows exactly which child is
contested. The screen suggests the **later** submission as the survivor
(the generic placeholder was created first, the person who claimed the
slot came second), but the suggestion is a default only; the auditor
decides.

The resolution that hands the child to the right sponsor is **ignore**:
the loser keeps its `sponsor_id`, its row is ignored (which blanks its
claim and drops it out of the match pool), and the survivor holds the
only claim on the angel id. The `not_duplicate` decision keeps both rows
and only clears the duplicate flag; the angel id still goes to the lower
sponsor id, so it settles nothing.

The matcher is unchanged: an undecided contest does not reserve the angel
id, and the lower sponsor id keeps it until the auditor acts.

**The id invariants.** A resolution never moves an id:

- a sponsor's `sponsor_id` never changes, whether the sponsor is
  ignored or released;
- an ignored family's `family_id` is never handed to another family;
- an ignored child's `angel_id` is never handed to another child;
- a family's angel letters do not skip; they read A, B, C.

#### 10.5.5 Assigned Angel ID claims

A sponsor's `prior_assigned_angel_ids` (the Zite "Assigned Angel ID
Code") names the children it claims. The screening run honours the
claim when the data is loaded, so the audit stage sees the child already
placed:

- a claim on a child that exists and that no other sponsor claims is
  placed on that child (`assigned_sponsor_id`, `assignment_source =
  "auto"`); a child that is already placed keeps its placement — the
  claim is a first placement, not a move, and the matcher re-applies
  every claim afterwards;
- a claim another sponsor also makes is a **contest**: nothing is
  placed, and the Duplications section (§10.5.4) settles who keeps the
  child;
- a claim that names no child cannot be honoured, so the sponsor gets
  the `ANGEL_CLAIM_NOTE` clarification note and its status becomes
  `needs_clarification`. The auditor fixes it on the sponsor's own row,
  where the claim field is editable.

A claim another sponsor also makes is not noted: the Duplications
section owns it.

The screen's AI step rebuilds each child row from the prepared row and
the model's corrections. It preserves the child's own assignment
columns — they are module-owned (§6.1), so the matcher and the manual
matcher own them and a re-screen must not undo them.

#### 10.5.6 The merged "Current (editable)" column

The Current column holds one **merged entry** for the whole group, not
one member's row. The server folds the group's submissions newest
first: a field's value is the newest member's non-blank value, and
where the newest member leaves the field blank an older member's value
fills it. Only the entity's editable fields are folded — linkage,
assignment, controls and the row's own key belong to the row the merged
entry is written to, and a merge must not move them.

The fold reads the members' **raw submissions** (the `duplicate_log`
record), because that is the only per-member data a family group has:
its members share one row.

The group detail carries the merged fields as `current` and the key of
the row they are written to as `current_row_key`. The auditor's edits
are saved with the whole editable column, so what the column shows is
what is written.

While a multi-member group has no recorded state row, the column (and
the sponsor pick) stay available even when every member but one is
decided (*Ignore* / *Not duplicate*), so the merged values can still be
carried. The audit's mode decides the recorded status: values carried →
`audited`, none → `resolved`. On the page the audit button reads **Mark
resolved** in this state; with unsaved column edits the confirm dialog
offers the choice — **Save and mark audited** carries the edited values
(and the sponsor pick) and records `audited`, **Mark resolved without
saving** finalizes the surviving entry as its stored row stands and
records `resolved`; the column's plain Save keeps the edited values on
that row without finalizing. Once the state row reads `resolved`, the
page hides
the column and a re-audit that carries values or a sponsor pick is
refused with `409`. Each released entry is signed off on its own audit
page. A still-pending group refuses a value or pick carried onto an
audited target row with `409 row_audited`. The column (and the pick)
always remain for groups with two or more undecided submissions and for
single-member groups, whose fold is the entry's own data.

For a **sponsor group** the merged entry's final sponsor number is the
auditor's choice. The Current column offers a select over the group's
member sponsor numbers; the chosen number names the member's row the
merged entry is written onto, and the audited entry keeps that number.
The pick is a selector, not a written value: the server strips it
before saving, so no row's `sponsor_id` changes.

- The members marked `ignore` keep their ignored rows, untouched.
- The member the pick left behind is closed out with `status = new`,
  like a released member: it awaits its own audit.
- A pick naming an ignored member's row is refused — an ignored row is
  an identity skeleton and cannot become the group's entry.
- A pick naming a number the group does not hold is refused.

The store is what bounds this. `final_sponsor`'s primary key is
`(season_id, sponsor_id)`, `commit_finals` refuses to drop a stored key
(`EntityRemovalError`), and no path in the system deletes a final row.
A sponsor number therefore cannot be moved from one row to another; the
pick chooses which existing row carries the merged entry.

#### 10.5.7 Navigation

The audit lists keep their filters in the query string, so a detail
link carries them and the back button restores the place in the table
the user came from. The detail endpoints take the list's own filter
parameters (`q`, `status` for the entity lists; `q`, `entity` for the
duplications) and return the neighbouring entries, computed from the
same ordering the list uses — so "next" and "previous" always mean the
adjacent row of the table the user is looking at.

### 10.6 Tests

`test/test_duplications.py` characterizes the service (list, detail, the
shared letter, the not-duplicate and ignore decisions, the audit trail,
marking a group audited) and the screening integration;
`test/test_sponsor_claims.py` characterizes the Assigned Angel ID
contest (detection, the group kind, the kind filter, the resolution)
and the id invariants;
`test/test_duplication_merge.py` characterizes the merged Current
column (the fold, the detail's merged fields) and the sponsor number
pick (the row it writes onto, the entry it closes out, and the two
refusals);
`test/test_angel_claims.py` characterizes the Assigned Angel ID claim
rule (the claim placed when the data is loaded, the contested claim, the
clarification note for a claim that names no child);
`test/test_api.py` adds the HTTP contract for the routes;
`frontend/test/duplications.test.ts` covers the list, the decision
table, the pending decisions, the ignore confirmation, the merged
column and the sponsor number pick;
`frontend/test/audit-nav.test.ts` covers the back button and the
neighbour links.
