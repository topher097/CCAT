# frontend/src/components/

## Responsibility

Reusable shared Vue components: entity editors/cards, dialogs/modals, charts, badges, navigation, dispatch table, and job/popup frames.

## Design

Presentational components; parents own data, permissions and API calls.

- `EntityEditor.vue` / `EntityModal.vue` — generic entity form with dirty-guard + conflict handling.
- `AuditNavCard.vue` — audit landing link card: valid-count headline, done/total progress bar (ignored excluded), status breakdown.
- `FamilyCard.vue` — one manual-match family card: angel-id-sorted children, select-all, assignment-state badge, hold release.
- `SponsorCardList.vue` — filterable/sortable single-select sponsor list for manual matching; full or dispatched sponsors are locked, each row links to dispatch.
- `SponsorCardList` rows expose details/assignments events; selection via `v-model`.
- `DispatchSponsorTable.vue` — filterable sponsor packet work list: status chips (needs action, ready, missing sheets/packet/email, failed, dispatched), search/affiliation/assignment filters, readiness sort, focus row; per-row sheet/zip/PDF downloads, generate packet, mark/undo dispatched, draft email.
- `SponsorEmailModal.vue` — sandboxed packet-email preview: envelope, editable subject/note, attachment list, duplicate-recipient confirm; save, regenerate and send (read-only when sent or unauthorized).
- `SponsorAngelsModal.vue`, `ChildSummary.vue`, `SpecialNeedsEditor.vue` — entity detail sub-views.
- `HoldDialog.vue`, `ConfirmDialog.vue`, `ConflictPanel.vue` — hold, confirmation and `row_version` conflict UI.
- `CheckInfoPopup.vue`, `PopupFrame.vue`, `JobPopup.vue` — popup frames and job progress.
- `PipelineRunForm.vue`, `RunMenu.vue`, `DispatchGenerationBar.vue` — pipeline/job controls.
- `StatsCharts.vue`, `DailyBarsChart.vue`, `StatusBadge.vue`, `AuditBackLink.vue`, `DevWarningModal.vue` — charts, badges, nav/footer bits.

## Flow

Parent view embeds component → props in, events out → store/api call by parent → reactive re-render. Dispatch table emits `openEmail`, `generatePacket`, `viewPacket`, `markDispatched`, `undispatch`; email modal emits `close`, `reload`, `save`, `send`, `regenerate`; family/sponsor cards emit selection and detail events.

## Integration

Consumed by `views/*` (`AuditLandingView`, `DispatchView`, `MatchView`, registry/audit views); depend on `stores/*`, `utils/*` (diff, conflict, format, sponsor) and `api/*` (`dispatch`, `commands`). Settings-specific components live in `settings/` (own map).
