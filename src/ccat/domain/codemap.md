# src/ccat/domain/

## Responsibility

Pure domain primitives — no HTTP, ORM, or I/O: value cleaning, phone normalization, age-at-Christmas computation, angel ID sorting, derived-column definitions, and column-spec protocols.

## Design

- **Protocols over concrete deps**: `_ColumnSpecLike`, `_ScreeningSettingsLike`, `_ConfigLike` — structural typing keeps the module decoupled from services/config.
- Pure functions with explicit inputs/outputs (`clean_value` returns `(value, error_note)` tuples; `compute_age_at_xmas(dob: str, xmas: date) -> int`).
- Module-level constants as single source of truth: `DERIVED_COLUMNS`, `SPECIAL_NEEDS_LABEL`, `EMAIL_RE`.
- `angel_sort_key` implements natural/numeric ordering for angel IDs.

## Flow

Raw workbook/screening values → `clean_value` / `normalize_phone` / `_parse_reported_age` → normalized domain values. Age derivation: DOB string + Christmas date → age, which drives eligibility and the `age_at_xmas` derived column.

## Integration

Depended on by `ccat.services.*` (pipeline, screening, stats), `ccat.db.repositories` (value coercion), and the frontend indirectly through API DTOs. Depends only on stdlib (re, datetime) and typed protocols.
