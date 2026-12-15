# Changelog

All notable changes to the FTKEK Smart Locker Component Bank are recorded here.
The repository-root `VERSION` file is the single source of truth for the current
version; every release is tagged `v<version>` in git.

## [1.1.0] - 2026-12-15

### Added
- **Account overview page** (`/account`): profile facts and RFID card status in one place; Change password returns here; students manage their card from it.
- **Staff portal commands** in Live Lockers: Open bay (fallback for a failed reader), tare, and two-step load-cell calibration. One-time, 15 s TTL, acknowledged by the controller and audited (`CONTROLLER_COMMAND_*`).
- **Per-bay weight-check switch** (`weight_check_enabled`, migration `b7c1d2e3f4a5`), applied by the controller on the next heartbeat.
- **Active server-session row** in Live Lockers (`COLLECT · authorized · 87s left`) so "Check server session" on the OLED has an answer in the portal.
- **RFID enrolment right after email verification**: the verification link signs the student in and opens the RFID page primed; the e-mail tells them to stand at the locker first.
- **Readable denial reasons** on the OLED (card not registered, e-mail not verified, locker fault, close the door, bay in use, bay not in use, nothing to open).
- **New OLED UI** (128x64): inverted header with locker id and Wi-Fi bars, large centred titles, blinking alert bands for breach / weight warning / inspection, a thick circular countdown arc while the door is open, completion notices after a clean close, and denied-scan messages that auto-dismiss after 5 s.
- **Serial diagnostics**: `p` adds fault reason, Wi-Fi status/SSID/IP/RSSI/BSSID/channel; `w` scans access points from the controller; boot prints `[LOCK]` / `[BREACH]` trace lines.
- **Version metadata**: `VERSION` file, `app/version.py`, `/health` includes `version`, the page footer shows it, and this changelog.
- **CI workflow** (`.github/workflows/tests.yml`): SQLite test suite, PostgreSQL concurrency suite, runtime image must not ship pytest.
- New tests for the command channel, denial reasons, weight toggle, account page, eligible policy, proxy handling and version metadata (232 tests in total).

### Changed
- PR-review hardening: inspection auto-clear now needs an explicit `fault=false`/`halted=false` report; queued controller commands are re-checked for a healthy closed idle bay right before delivery; command fields are excluded from stored status replays; firmware validates `command_locker_id`, applies the `startAnytime()` fail-closed guards before a portal-open pulse, and keeps the command result until a status reply is acknowledged; verification emails only give locker/RFID instructions to students; the simulator posts to `/login`; GET `/logout` shows a CSRF confirmation page (POST clears); staff can replace their own card (`staff_managed`, migration `e1a2b3c4d5e6`); live polling updates command-form visibility; both reminder dialogs contain keyboard focus (inert background); weight init is independent of the sampling switch, tare/calibrate are deferred to a later tick, and signed calibration factors are accepted.
- Image security: the Dockerfile's `base` stage now runs `apt-get update && apt-get -y upgrade --no-install-recommends`, so Debian security updates (glibc, openssl, libzstd, passwd, …) are applied on top of the periodically-rebuilt `python:3.12-slim` tag. The rebuilt image reports no pending upgrades; `pip-audit -r requirements.txt` finds no known Python dependency vulnerabilities. Rebuild with `docker compose build --pull web` to pick up future base updates.
- **Portal Open bay** now runs the same untimed staff-maintenance cycle as a staff card tap: no session, no breach and no inspection fault (the command token is the maintenance access id, audited as `STAFF_MAINTENANCE_UNLOCK`). The 30 s close-the-door countdown ring and ajar alarm now apply to load / collect / clearance sessions only — staff maintenance (card or portal) shows `Staff Maintenance` with `Open locker` / `Close door`.
- HTML emails now share a branded, table-based layout (`email/_message.html`): dark-blue header, white content card, a details table (request, locker, reason, ready/expiry/collected), blue CTA buttons for the verification and password-reset links, and a footer with the UTC / Asia/Kuala_Lumpur note. Plain-text emails are unchanged.
- Students are told which locker holds their components: the ready email now says "in locker L01" (plus a Locker detail line), **My requests** has a **Locker** column, and the catalogue shows a **Ready for pickup** banner with the locker and a link to the request.
- Checkout requires a registered RFID card: for a student with no `rfid_uid`, the cart's **Submit Component Request** is blocked and opens a **Register your RFID card first** dialog (link to `/student/rfid`); the server also rejects `POST /student/checkout` with 400 and the same message.
- Logout no longer 404s/405s when the URL is opened directly: `/logout` and `/logout/` accept GET as well as the header button's CSRF-protected POST, clear the session, show "You have been logged out." and return to the login page.
- Catalogue filters: changing **Category**, **Subcategory** or **Available only** applies immediately (no Filter click needed); the **Search specifications** box still submits with Filter or Enter, so typing never reloads the page.
- Registration asks for the password twice (**Retype password**): the browser blocks a mismatch via `setCustomValidity`, and the server independently rejects it (`The passwords do not match.`) with a field-level error and error-summary link.
- The login/register pages use a two-column, equal-height layout: a role intro panel (students / lecturers / staff hints) beside the form, single column on small screens.
- One role-neutral login/registration form: the account email decides (students `@student.utem.edu.my`, lecturers `@utem.edu.my`; staff are never self-registered and are created in Accounts by existing staff). The role switcher, role-scoped `/login/<role>` and `/register/<role>` pages and the "Choose your portal" landing cards are gone; old role URLs redirect to `/login` or `/register`, and guests at `/` go straight to `/login`.
- Staff accounts without a linked RFID card get a dialog after login: press **Start**, tap the card on the locker reader within the 60-second window, and it is linked (the tap-enrolment service now covers staff as well as students; a card owned by another account is rejected). "Not now" dismisses the dialog for the session.
- Accounts page card management is tap-only as well: press **Register card by tap** (or **Replace card by tap**) on a row and tap the account's card at the reader within 60 s. The window is a staff-started `RFIDEnrollmentSession` (`actor_id`, migration `d1e2f3a4b5c6`) audited as `ACCOUNT_RFID_BIND` / `ACCOUNT_RFID_REPLACE` with the staff member as actor. The manual UID input and the old bind/replace POST are removed; **Remove card** stays.
- Configuration is centralised in `app/config.py`: `APP_BASE_URL`, `VERIFICATION_*`, `AUTH_RATE_LIMIT`, `SMTP_TIMEOUT_SECONDS` and the `EMAIL_*` timing keys no longer read `os.getenv` ad hoc from routes/services. `AUTH_RATE_LIMIT` is now an integer count (the historical `10/minute` form is still accepted).
- Shared `utc()` helper de-duplicated (hardware now imports the `presence` version); duplicated test helpers (`csrf`, `device_status`) consolidated.
- `ProxyFix` is enabled only with `TRUST_PROXY_HEADERS=true`, keeping the login rate limit per client behind a reverse proxy.
- Multi-stage `Dockerfile`: the runtime image no longer ships pytest or pdfplumber; compose gains a profile-gated `test` service; Mailpit data is persisted in a volume; pip cache mount.
- Dependencies are pinned through `requirements*.in` -> `pip-compile` lock files.
- Password hashing is fast only inside the pytest process.
- Packing queue keeps `LOADING_IN_PROGRESS` orders, auto-refreshes every 5 s and shows the active session; the staff nav label is shorter.
- A repeat staff tap re-pulses an unopened LOAD session; the controller accepts a replacement grant while the door never opened.
- Authorization window is configurable (documented 30 s default; the bench runs 120 s) and the controller's window must match.
- SPI pins are configurable in `config.h` (bench uses SCK 16, MISO 2, MOSI 4, SS 17, RST 15; reference defaults remain 18/19/23/5/4).

### Fixed
- Inspection faults auto-clear when the controller reports a healthy closed bay; a single staff tap also clears.
- False "Unreconciled server session" fault when the controller's own new session started while a clearance receipt was pending.
- Stale `fault_reason` kept being shown after a breach auto-cleared.
- Stale scan text (`LOAD: L01 / Open then close`) stayed on the OLED after the door closed.
- Mailpit messages now survive container restarts.
- A test assumption that hard-coded the authorization window.
- Test-suite flake: when the host clock steps backwards (Windows/WSL time sync), itsdangerous treats fresh CSRF and session-cookie timestamps as expired. The test app now skips those age checks only (signatures and session comparison still enforced) and `tests/test_clock_steps.py` covers the backward-step case deterministically.

## [1.0.0] - 2026-12-12

- Initial public release: role-based portals, component catalogue, cart and checkout, lecturer approval, locker assignment, sequenced door-cycle verification, staff maintenance, RFID registration and the e-mail outbox.
