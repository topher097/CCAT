# Email one-time-code login — implementation plan

Status tracking file. Update checkboxes as work lands.

## Requirements (from user)

1. Login by **email one-time code**, generated with **PyOTP**.
2. Code emails sent **from `coppercountryangeltree@gmail.com`** using the
   tooling already in the repo (`ccat.mail` Gmail transports, same
   credential settings as dispatch).
3. Admin page lists the **emails allowed to log in**; any other email
   gets "contact coppercountryangeltree@gmail.com".
4. **"Remember me for 30 days"** checkbox on login; token security
   state-of-the-art (reuses existing: 256-bit random token, sha256 at
   rest, HttpOnly/SameSite=Strict cookie, Secure outside dev).
5. **Latest login time per user** recorded and shown on the Admin page.
6. Markdown plan + progress tracking (this file).

## Design (smallest complete change)

### Data model (Alembic revision `0015`)

- `users.email` (Text, nullable, unique) — the login identity and the
  Admin-page allowlist. `users.last_login_at` (tz datetime, nullable).
- New table `login_codes`:
  `id, email (Text), secret (Text — per-row pyotp HOTP base32),
  code_hash (sha256 hex of the code), expires_at, attempts, consumed_at,
  created_at`. Codes are single-use, 10-minute expiry, max 5 attempts.

### OTP generation (PyOTP)

- `code = pyotp.HOTP(pyotp.random_base32()).at(0)` → 6 digits.
- Verify by `pyotp.HOTP(row.secret).verify(submitted, 0)` plus a
  `secrets.compare_digest` against the stored hash.
- Storing the per-row secret lets verification recompute without
  storing plaintext codes; the code itself is only ever hashed at rest.

### Auth flow (`ccat/api/auth.py` + `routes/auth.py`)

- `ApiSpec.auth_mode` gains `"otp"` (default stays `dev`; prod deploys
  set `otp`). `ApiSpec` gains `otp_code_ttl_minutes=10`,
  `otp_max_attempts=5`, `remember_days=30`, `otp_sender_email`
  (default `coppercountryangeltree@gmail.com`).
- `OtpAdapter` (existing stub) implemented: `authenticate(session,
  email)` → active user with `User.email == email` (lowercased), else
  None. `adapter_for` returns it for mode `otp`.
- `issue_session` gains optional `ttl_hours` override; verify route
  passes `remember_days*24` when the box is checked.
- New routes:
  - `POST /auth/request-code {email}` — rate-limited; unknown/inactive
    email → **403 `email_not_authorized`** with the contact message;
    known email → insert `login_codes` row and send the email (Gmail
    transport reused from dispatch settings; sending wrapped so a
    mail-not-configured error surfaces as 503 `mail_unavailable`).
    Audit event `otp_requested`.
  - `POST /auth/verify-code {email, code, remember}` — rate-limited;
    newest unconsumed row for the email; attempts capped (429 after
    cap); wrong/expired → 401 `invalid_code` (row consumed/failed
    attempts recorded); success → consume row, issue session, set
    cookie (`max_age` only when remember), update
    `users.last_login_at`, audit `login`. No CSRF needed (no session
    yet), same as dev login.
  - `GET /auth/mode` → `{"auth_mode": ...}` so the SPA can render the
    right login form.
- Dev mode (`/auth/login` username) unchanged.

### Admin / users API

- `UserView` + `email`, `last_login_at`. `UserCreate`/`UserPatch` +
  optional `email`. `routes/users.py` enforces email uniqueness
  (409). Email is the login allowlist: an account with no email or
  `active=false` cannot receive codes.

### Frontend (Vue SPA)

- `LoginView.vue`: `GET /auth/mode` picks the form.
  - `otp`: two steps — email → (send code) → code input +
    **"Remember me for 30 days"** checkbox. 403 renders the
    contact-coppercountryangeltree message verbatim from the API.
  - `dev`: existing username form.
  - `session` store gains `requestLoginCode`, `verifyLoginCode`.
- `AdminView.vue`: Create form gains Email; users table gains Email
  (editable) and **Last login** columns; email saved via existing
  patch endpoint.
- `frontend/src/api/users.ts` types + new auth helpers; regenerate
  `schema.d.ts` (`scripts/export_openapi.py` + `npm run gen:api`).

### Tests

- Backend: `test/test_api.py`-style OTP tests — happy path (code from
  captured transport), wrong code, expired, attempt cap, remember
  extends session TTL, unauthorized email → 403 message, last_login
  set, dev mode untouched. Fake transport injected via
  `monkeypatch`/config.
- Frontend: vitest for LoginView step flow + AdminView new columns
  (follow existing view tests if present; skip if none cover views).

## Progress

Branch: `feat/otp-email-login`.

- [x] Recon: auth/session infra, mail transport, users routes, Admin
      view, config, migrations style
- [x] Backend lane: models + migration `0015`, config, OTP flow in
      `ccat/api/auth.py` + `routes/auth.py`, users DTO/routes, tests
      (`test/test_api_otp.py`, 11 tests)
- [x] Frontend lane: LoginView two-step UI + remember checkbox,
      AdminView email/last-login, session store + api client
      (`frontend/src/api/auth.ts`, `frontend/test/login.test.ts`)
- [x] Reconcile: diffs scope-checked, `openapi.json` + `schema.d.ts`
      regenerated, `test_all_tables_present` fixed for `login_codes`
- [x] Full verification: pytest 1044 passed (incl. 11 OTP tests);
      frontend build exit 0; vitest 319 passed
- [x] Plan checkboxes closed out

## Hardening pass (round 2)

- [x] Backend: login_failed audit events w/ reasons; single active code
      per email (new request invalidates old, success consumes the
      rest); mail outcome checked (non-sent → 503, code voided);
      per-email rate limits (5/10min request, 10/10min verify) +
      limiter pruning; email/code format validation (whitespace
      trimmed before validation); cookie_secure config override;
      docs/openapi disabled outside dev; security headers +
      Cache-Control no-store on /api
- [x] Frontend: onUnauthorized(path) keeps redirect query + shows
      "session expired" notice (not for anonymous cold loads); no
      navigation when already on /login; redirect sanitization;
      digits-only code input; use-a-different-email back link
- [x] Reconcile: diffs scope-checked, padded-email regression fixed +
      regression test; full suite 1055 passed, frontend 325 passed;
      container rebuilt and live-verified (mode otp, docs/openapi 404,
      security headers, 401 + contact-message flows)

## Hardening pass (round 2) — done above

## Account model simplification (round 3)

Request: username IS the display name; no separate display_name on
users (sponsor/address display_name untouched).

- [x] Backend: drop users.display_name (Alembic 0016), remove from
      UserView/UserCreate/UserPatch/MeView/AuthUser/routes, seed
      already clean, dbconsole tests moved to last_login_at; full
      suite 1055 passed
- [x] Frontend: AdminView single name field + column, users.ts types,
      MeView consumers, test fixtures; build + 325 vitest passed
- [x] Reconcile: openapi/schema regen, container rebuilt, db-upgrade
      applied 0016 live (users columns verified: no display_name)

## Known limits (documented, not defects)

- Rate limiter is per-IP 5/min shared across request-code + verify-code
  (pre-existing single-process limiter).
- Mail sending blocks the event loop briefly, same as the dispatch
  page's existing pattern.
- Production deploy must set `api.auth_mode = "otp"` and authorize the
  sending account with `ccat mail-authorize` (sender
  `coppercountryangeltree@gmail.com`).
