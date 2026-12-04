# frontend/src/components/

## Responsibility

Reusable shared Vue components: entity editors/cards, dialogs/modals, charts, badges, navigation, and job/popup frames.

## Design

Key components: `EntityEditor.vue` / `EntityModal.vue` (generic entity form with dirty-guard + conflict handling), `ChildSummary.vue`, `FamilyCard.vue`, `SponsorCardList.vue`, `SponsorAngelsModal.vue`, `SponsorEmailModal.vue`, `HoldDialog.vue`, `ConfirmDialog.vue`, `ConflictPanel.vue` (row_version conflicts), `CheckInfoPopup.vue`, `PopupFrame.vue`, `JobPopup.vue` (job progress), `PipelineRunForm.vue`, `RunMenu.vue`, `DispatchGenerationBar.vue`, `DispatchSponsorTable.vue`, `StatsCharts.vue`, `DailyBarsChart.vue`, `StatusBadge.vue`, `AuditNavCard.vue`, `AuditBackLink.vue`, `DevWarningModal.vue`, `SpecialNeedsEditor.vue`.

## Flow

Parent view embeds component → props in, events out (`@save`, `@confirm`, ...) → store/api call by parent → reactive re-render.

## Integration

Consumed by `views/*`; depend on `stores/*`, `utils/*` (diff, conflict, format), and `api/*`. Settings-specific components live in `settings/` (own map).
