# src/ccat/engines/

## Responsibility

External verification adapters: email validation (ZeroBounce), address validation (Nominatim/OpenStreetMap), phone validation (Twilio Lookup). No `scripts/` paths — adapters live here only.

## Design

- **Adapter pattern**: one module per external service, each exposing `verify_*`/`lookup_*`/`check_*` plus a raw `*_check`/`validate` function usable from CLI scripts. Credentials resolved at call time (`_resolve_credentials`), so the module degrades gracefully when unconfigured (`credentials_available()`).
- ZeroBounce: `OutOfCreditsError` guard (`_credit_guard`), single + bulk validation, `get_balance`.
- Twilio: `_requested_fields` packages lookup fields; `lookup_phone` vs `verify_phone` (full vs. line-status-only responses); errors mapped to text responses via `_error_response`.
- Nominatim: `build_query` + `check_address`, polite single-request usage.

## Flow

Caller passes raw value + optional key/config → adapter resolves credentials → HTTP call → normalized string/dict response (screening writes the verdict into row screening notes).

## Integration

Consumed by `ccat.services` screening/generate flows and by legacy CLI scripts (`scripts/zerobounce_email_check.py` etc. are backward-compat shims onto these modules). Depends on `twilio`, `zerobounce`/HTTP client libs only.
