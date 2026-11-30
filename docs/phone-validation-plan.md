# Phone Validation (Twilio Lookup v2) — Implementation Plan

Status legend: `[ ]` todo · `[~]` in progress · `[x]` done · `[!]` blocked

## Goal

Add a phone-number validation module that mirrors the existing email
(ZeroBounce) and home-address (Nominatim) validation modules:

1. A new engine, `src/ccat/engines/twilio_phone_check.py`, that validates a
   phone number with the **Twilio Lookup v2** API
   (`GET https://lookups.twilio.com/v2/PhoneNumbers/{PhoneNumber}`).
2. Results are **saved and cached in the database** (new `phone_checks` +
   `phone_check_targets` tables), so a number is never looked up twice in a
   season.
3. The screening stage runs the check and the SPA shows a **validation-status
   indicator for every phone number** (family primary phone, family secondary
   phone, sponsor phone).

## Twilio Lookup v2 facts (verified against the official reference)

Source: <https://www.twilio.com/docs/lookup/v2-api> and
<https://www.twilio.com/docs/lookup/v2-api/line-type-intelligence>.

- **Basic Lookup is free** and performs the phone-number validation this
  module needs: it returns the number in E.164 and national format plus
  `valid` (boolean) and `validation_errors`.
- Response properties (always present): `calling_country_code`,
  `country_code`, `phone_number` (E.164), `national_format`, `valid`,
  `validation_errors`, `url`. Data-package properties are `null` unless the
  matching package is requested via `Fields`.
- `validation_errors` values: `TOO_SHORT`, `TOO_LONG`,
  `INVALID_BUT_POSSIBLE`, `INVALID_COUNTRY_CODE`, `INVALID_LENGTH`,
  `NOT_A_NUMBER`.
- `valid` means "in a valid range that can be freely assigned by a carrier to
  a user" — a numbering-plan check, **not** a reachability check.
- **Line Type Intelligence is a paid add-on** (`Fields=line_type_intelligence`):
  returns `type` (`mobile`, `landline`, `fixedVoip`, `nonFixedVoip`,
  `tollFree`, `premium`, `sharedCost`, `uan`, `voicemail`, `pager`, `unknown`),
  `carrier_name`, `mobile_country_code`, `mobile_network_code`, `error_code`.
  **Off by default** — it costs money per lookup for every number in the
  database.
- **Authentication** is HTTP Basic with an API key SID as the username and
  the API key secret as the password. Python:
  `Client(api_key, api_secret, account_sid)` then
  `client.lookups.v2.phone_numbers("+14159929960").fetch(fields=...)`.
- The `twilio` Python SDK is **not** currently a dependency; it is added by
  this work (`twilio>=9.13.0`).

## Open item — credentials (resolved)

`TWILIO_API_KEY` was **not present** in `.envrc.private` at the start
(only `ZITE_API_KEY`, `ZEROBOUNCE_API_KEY`, `OPENCODE_SERVER_PASSWORD`,
`CCAT_SESSION_SECRET`, `GOOGLE_SERVICE_ACCOUNT_KEY` were), and Twilio's
API-key auth needs the matching secret too, so a single `TWILIO_API_KEY`
value is not enough on its own.

The engine therefore accepts any of these shapes, in this order:

| Shape | Environment |
|---|---|
| Account SID + Auth Token | `TWILIO_ACCOUNT_SID` + `TWILIO_AUTH_TOKEN` |
| API key SID + secret | `TWILIO_API_KEY` + `TWILIO_API_SECRET` (or `TWILIO_API_CLIENT_SECRET`) |
| API key SID + secret in one value | `TWILIO_API_KEY="SKxxxx:secret"` |

The deployment stores the key SID as `TWILIO_API_SCI` (with the secret in
`TWILIO_API_CLIENT_SECRET`); the engine accepts `TWILIO_API_SCI` as an
alias for `TWILIO_API_KEY`.

- [x] Operator added the credentials to `.envrc.private`. The live smoke
test ran: `+14159929960` → `status="valid"`, national format
`(415) 992-9960`, the full payload in `raw_response`; `+141599299600` →
`status="invalid"` with `validation_errors="TOO_LONG"`.

## Scope

In scope:

- Engine module + a pure phone normalizer in `ccat.domain`.
- `phone_checks` / `phone_check_targets` tables, an Alembic revision, and
  the repository read/append/status methods.
- Config spec `phone_check`, the screening-stage check, the `skip_phone_check`
  run option, and `phone_checked` on the screen result.
- Audit API surfacing `phone_status` (and `phone_secondary_status`).
- SPA badges for phone validation status, plus the "skip phone validation"
  checkbox on the screening run form.

Out of scope (deliberate):

- The **legacy workbook** path (`ccat/screening.py` `check_emails` /
  `check_addresses`, `ccat/io.py` `SHEETS`, `ccat/db/migration_io.py`
  `_KNOWN_SHEETS`). The live store is SQLite; the workbook is an import/export
  format only. The phone log lives in the DB like the DB-side email/address
  logs do.
- Line Type Intelligence lookups (paid; flag exists, default off).
- Caller Name / SIM Swap / Reassigned Number packages.
- Any change to the OpenAPI schema: the audit list/detail DTOs carry
  untyped dicts (`EntityListPage.items: list[dict[str, Any]]`,
  `EntityDetail.diagnostics: dict[str, Any]`), so `phone_status` rides along
  without a DTO change.

## Contracts (agreed before implementation; lanes code against these)

### 1. `ccat.domain.normalize_phone(phone: str) -> str`

Pure, stdlib-only (the domain module is dependency-neutral by contract).
Returns the **replay key** for a phone number:

- `+` prefix, 8–15 digits → the E.164 form (`+19065551234`).
- 10 digits → `+1` + digits (US).
- 11 digits starting with `1` → `+` + digits (US).
- anything else → the digits only (`555`), which is still a stable,
  unique key and lets Twilio itself report the format error.

Extensions (`x123`, `ext. 4`, `;123`) are cut before digit extraction.

### 2. `ccat.engines.twilio_phone_check.lookup_phone(...)`

```python
def lookup_phone(
    phone: str,
    api_key: str | None = None,
    api_secret: str | None = None,
    account_sid: str | None = None,
    line_type_intelligence: bool = False,
    timeout: float = 30.0,
) -> dict[str, Any] | None
```

Returns a result dict with keys `phone`, `status`, `validation_errors`,
`line_type`, `carrier_name`, `national_format`, `country_code`,
`raw_response` — or `None` when the API call itself failed (network error,
auth error, 5xx). `status` is `"valid"` or `"invalid"`. A Twilio 404 is
treated as `"invalid"`.

`None` means "not checked" — the number stays unchecked and is retried on the
next run (same rule the ZeroBounce engine uses).

`raw_response` is the **entire** API response serialized as JSON, field for
field (the email module stores the whole ZeroBounce payload the same way).

### 3. Log row shape (mirrors `email_validation_log`)

```python
{
    "source_sheet": str,       # "family_submissions" / "sponsor_submissions"
    "zite_record_id": str,
    "field": str,              # "phone" / "secondary_phone"
    "phone": str,              # as typed by the family
    "status": str,             # "valid" | "invalid"
    "validation_errors": str,  # comma-joined Twilio codes ("" when valid)
    "line_type": str,          # "" unless the paid package was requested
    "response_json": str,      # the full Twilio payload
    "checked_at": str,         # ISO-8601, shared per run
}
```

### 4. Repository (`src/ccat/db/repositories.py`)

```python
async def phone_log_rows(self) -> list[dict[str, Any]]: ...
async def phone_statuses(self) -> dict[str, str]: ...   # normalized phone -> status
async def append_phone_log(self, rows, actor=None) -> int: ...
```

`append_phone_log` replays by `normalize_phone(row["phone"])`: the first
occurrence of a normalized number inserts one `phone_checks` row plus one
`phone_check_targets` row; later occurrences of the same number in the same
batch are skipped (same rule as `append_email_log`).

`sheet_rows("phone_validation_log")` returns `phone_log_rows()` and
`sheet_names()` includes `"phone_validation_log"`.

### 5. Config (`src/ccat/config.py`)

```python
class PhoneCheckSpec(BaseModel):
    enabled: bool = False     # off in code so unit tests never call Twilio
    workers: int = 4
    delay: float = 0.25
    line_type_intelligence: bool = False
    timeout: float = 30.0
```

`enabled` defaults to **False** in the model: the unit-test configs are built
from the model, not from the JSON, and a default of `True` would make every
screening test reach for the network. The deployed configs
(`config/ccat_2026.json`, `config/ccat_docker.json`) set `"enabled": true`.

### 6. Audit API

`ccat.services.db_audit.validation_statuses(repo, entity, rows)` returns
`key -> {"email", "address", "phone", "phone_secondary"}`:

- `phone` — the status of the row's `phone` (family and sponsor).
- `phone_secondary` — the status of the family's `secondary_phone`
  (`None` for sponsors, which have no second number).

`api/routes/audit.py` puts `phone_status` / `phone_secondary_status` into
the list items and the detail `diagnostics`.

## Work breakdown (lanes)

| Lane | Scope | Write scope |
|---|---|---|
| A | Engine + normalizer + dependency | `src/ccat/engines/twilio_phone_check.py`, `src/ccat/domain/__init__.py`, `pyproject.toml`, `uv.lock`, `test/test_phone_engine.py` |
| B | Database layer | `src/ccat/db/models.py`, `alembic/versions/20261129_0012_phone_checks.py`, `src/ccat/db/repositories.py`, `test/test_db.py` |
| C | Application layer | `src/ccat/config.py`, `config/*.json`, `src/ccat/services/db_pipeline.py`, `src/ccat/services/results.py`, `src/ccat/services/db_audit.py`, `src/ccat/api/routes/audit.py`, `src/ccat/__init__.py`, `test/test_db_pipeline.py`, `test/test_api.py` |
| D | Frontend | `frontend/src/views/AuditListView.vue`, `frontend/src/components/EntityEditor.vue`, `frontend/src/components/PipelineRunForm.vue`, `frontend/test/*.ts` |

Lanes A, B and D are independent. Lane C depends on the contracts above and
on A + B.

## Progress

- [x] Recon: email/address validation flow, DB tables, repository methods,
      screening stage, audit API, SPA indicators, config, CLI flags.
- [x] Twilio Lookup v2 reference verified (endpoint, auth, response shape,
      free vs paid packages).
- [x] Credentials audited — `TWILIO_API_KEY` missing from `.envrc.private`
      and insufficient alone; three accepted shapes implemented.
- [x] Plan written.
- [x] Lane A — engine, normalizer, dependency.
- [x] Lane B — tables, migration, repository.
- [x] Lane C — config, screening stage, audit API.
- [x] Lane D — SPA indicators.
- [x] Credential pre-flight: `credentials_available()` + an early bail in
      `_check_phones_db`, so a screening run without Twilio credentials is
      a no-op instead of N wasted lookups. `TWILIO_API_SCI` /
      `TWILIO_API_CLIENT_SECRET` accepted as deployment aliases.
- [x] `skip_phone_check: True` added to every DB screening call site in
      the test suite (the email/address checks follow the same rule).
- [x] `/diagnostics/phones` endpoint + the `phone_checks` overview count,
      regenerated `frontend/openapi.json` and `schema.d.ts` (only the new
      endpoint changed).
- [x] Reconciliation + full checks: `pytest` **1020 passed** in both
      environments (credentials absent, and credentials present via direnv —
      identical results, so the suite never calls Twilio); 1 pre-existing
      failure in the in-flight duplication work. `vitest` 307 passed,
      `vue-tsc` clean, `npm run build` clean, `ruff` clean, `ty` — only the
      9 pre-existing diagnostics in the in-flight `test/test_duplications.py`.
- [x] Live smoke test with the credentials in place.

## Results

- `+14159929960` → `valid`, national format `(415) 992-9960`, country `US`,
  the entire response serialized in `raw_response`.
- `+141599299600` → `invalid`, `validation_errors="TOO_LONG"`.
- Cache: the replay test shows a second screening run performs **zero**
  Twilio calls.

## Notes / decisions

- **Status vocabulary** is `valid` / `invalid` only. The SPA's existing
  `checkClass()` already maps `valid` → `check-ok` and `invalid` →
  `check-bad`, so the frontend needs no new status vocabulary and no change
  to `frontend/src/utils/status.ts`.
- **One badge per phone number**: a family shows `phone:` and (when the
  secondary number was checked) `phone 2:`; a sponsor shows `phone:`. The
  email badge only shows the primary address today; the phone badge covers
  both family numbers because both are dialed.
- **Replay key vs lookup value**: the key is `normalize_phone(...)`; the value
  sent to Twilio is the same string (E.164 when the country is known, digits
  otherwise). Twilio defaults the country to US for national format.
- **No rate limit** is applied to Twilio beyond the configured worker count
  and delay — Lookup v2 has no documented per-second cap like Nominatim.
- **Credential pre-flight**: the stage bails out before spawning any worker
  when no credential shape resolves, so a screening run on a machine without
  Twilio credentials costs nothing. `test_screen_db_phone_replay` pins
  credentials explicitly because it exercises the stage itself.
- **Credential env aliases**: the deployment stores the key SID as
  `TWILIO_API_SCI` and the secret as `TWILIO_API_CLIENT_SECRET`; both are
  accepted alongside the Twilio-standard `TWILIO_API_KEY` /
  `TWILIO_API_SECRET`.
