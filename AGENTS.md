# AGENTS.md - FTKEK Smart Locker Component Bank



## Project Overview

Web-based electronic component request, lecturer approval, and RFID Smart Locker management system for FTKEK, UTeM. Developed on Windows (x86_64 Docker Desktop). Raspberry Pi 5 (ARM64) is the deployment target and has not yet been validated on hardware. The ESP32 DevKit V1 controller communicates with the backend over local Wi-Fi using REST/JSON.



## Tech Stack and Portability Rules

- Backend: Python 3.12, Flask, SQLAlchemy, Gunicorn (`--workers 1 --threads 4`; keep the single worker because the login and ESP32 rate-limit buckets live in process memory, so extra workers would multiply every limit. The expiry scheduler and the email outbox are already multi-worker safe via a PostgreSQL advisory lock and a `SKIP LOCKED` lease), Jinja2 with clean mobile-first responsive CSS.

- Database: PostgreSQL 17 (`postgres:17-alpine`) in Docker Compose with named volume `/var/lib/postgresql/data`; use SQLite in-memory for `pytest`.

- Dependencies: `requirements.in` and `requirements-dev.in` hold the ranges you edit; the matching `requirements.txt` and `requirements-dev.txt` are `pip-compile` output and pin every transitive dependency. After editing an `.in` file, regenerate both inside a Linux environment (for example the `python:3.12-slim` image) with `pip-compile requirements.in && pip-compile requirements-dev.in`, so the platform-specific wheels match the deployment target. Never hand-edit the generated `.txt` files.

- Email Testing: `axllent/mailpit` container in Docker Compose (SMTP port 1025, Web UI port 8025) for local dev mode, with `.env` toggle to switch to real TLS SMTP for live demos.

- Cross-Platform Safety: Use official multi-arch images (`python:3.12-slim`, `postgres:17-alpine`, `axllent/mailpit`). Never use x86-only binaries or hardcoded Windows paths. Use forward slashes and environment variables everywhere.



## Official Component Catalogue Rules

- Source catalogue PDF is located at `data/senarai_komponen_2022.pdf` (UTeM Stor Komponen Berpusat, 25 categories).

- Parse the PDF into a clean, reviewable `data/components_catalog.json` via `scripts/parse_catalog.py`, handling both standard 3-column tables and multi-column matrix tables (Fixed Resistor wattages, Multiturn Presets, Presets) and cleaning minor OCR artifacts (e.g., `1RO`/`IRO` -> `1R0`).

- Component model fields: `sku` (unique), `category`, `subcategory`, `name`, `specification`, `item_type` (`consumable` or `borrow_only`), `remarks`, `physical_stock`, `reserved_stock`, `low_stock_threshold`, `is_active`.

- Flag items marked "Item can only be borrowed" (e.g., Raspberry Pi 3 Model B) with `item_type = 'borrow_only'`.

- Seed realistic default stock quantities in `seed.py` (including a few items at `0` stock and low stock so availability filtering and low-stock alerts are immediately testable).



## Strict Business Rules

- Roles: `student`, `lecturer`, `staff`. Enforce server-side RBAC on every route.

- PDPA 2010 Compliance: Store ONLY full name, matric/staff ID, email, hashed password (`werkzeug.security`), and 13.56 MHz RFID UID. Display a clear data-purpose consent notice on registration.

- Request State Machine:

  `PENDING_APPROVAL`, `REJECTED`, `APPROVED_PENDING_PACKING`, `LOADING_IN_PROGRESS`, `READY_FOR_COLLECTION`, `COLLECTED`, `EXPIRED_UNCLAIMED`.

- Locker State Machine (default 4 lockers: `L01` to `L04`):

  `AVAILABLE`, `RESERVED_FOR_LOADING`, `OCCUPIED`, `OCCUPIED_EXPIRED`.

- Concurrency: Always wrap stock reservations and locker assignments in SQLAlchemy transactions using `.with_for_update()`.

- ESP32 Security: Protect all `/api/esp32/*` routes with an `X-API-Key` header matching `ESP32_API_KEY` from `.env`.

- Door Completion Guard: Only mark an order `COLLECTED` after the locker door transitions `OPEN` -> `CLOSED` (reject premature close events).



## Email and Account Verification Policy

- Normalize all emails to lowercase and trim whitespace before validation and storage.

- Student Registration:

  - Must strictly match `^[a-z0-9]+@student\.utem\.edu\.my$`.

  - Email prefix must match the entered Matric Number (case-insensitive). Use a synthetic identity when testing.

  - Requires email verification (verification link or 6-digit OTP) before login/requesting.

  - Verifying a student account signs them in and sends them to the **RFID Card** page with the registration window primed, so the verification email must tell them to be at locker `L01` before they click. Students can re-register or change their card later from **Account -> Manage RFID Card**.

- Lecturer Registration and Single Test Exception:

  - Must strictly match `^[a-z0-9._-]+@utem\.edu\.my$` (explicitly reject `@student.utem.edu.my`).

  - Single Test Exception: When `ENABLE_TEST_LECTURER=true`, allow only an exact case-insensitive match to the address explicitly set in `TEST_LECTURER_EMAIL` outside `@utem.edu.my`.

  - `ENABLE_DEMO_SEED=true` adds synthetic demo users. Separately, `ENABLE_TEST_LECTURER=true` seeds one test lecturer at the configured address so students can select that account during testing.

  - Requires email verification before approving requests (seeded demo/test accounts may be marked verified by `seed.py`).

- Staff Accounts:

  - Accept any valid RFC email format (not restricted to UTeM domains).

  - Public self-registration for `staff` is strictly forbidden. For a real deployment, follow the first-staff runbook in `docs/deployment.md`, separately from optional demo seeding. An authenticated staff user manages subsequent staff accounts.

- Non-Blocking Email Delivery:

  - Dispatch emails asynchronously (background thread) so HTTP requests and ESP32 API calls never block on SMTP. Log all delivery errors cleanly.



## ESP32 Firmware Pin Safety Rules (Phase 5)

- Bench hardware is one locker, `ACTIVE_LOCKER_ID=L01`; preserve the four-bay backend (`L01`–`L04`) for future expansion. Unpopulated slots report `UNKNOWN`. Full wiring is at the top of `esp32_locker.ino` and in `docs/deployment.md`.
- SPI pins come from `firmware/esp32_locker/config.h` (not hard-coded). `config.example.h` defaults: MFRC522 SCK/MISO/MOSI 18/19/23, CS 5, RST 4. The current bench uses SCK 16, MISO 2, MOSI 4, CS 17, RST 15 (MISO/RST are strapping pins — the first thing to move if uploads or boot misbehave). Fixed on the board: U8g2 SH1106 (or SSD1306) OLED SDA 22/SCL 21, address `0x3C`; relay 13; built-in lock status switch 14 (`INPUT_PULLUP`); passive buzzer 27; HX711 DAT 32/CLK 33.
- Relay defaults active HIGH (`RELAY_ACTIVE_LOW=false`); drive OFF before OUTPUT and use external inactive bias during reset. Switch defaults LOW locked/HIGH unlocked (`UNLOCKED_IS_LOW=false`). Verify actual hardware polarity before coil power.
- Use `firmware/calibrate_load` to measure counts per gram and set `CAL_FACTOR`; see deployment guide. Physical bench checks and Raspberry Pi 5 ARM64 deployment remain hardware-pending.

- Hardware safety constraints:

  - Never assign boot strapping pins (GPIO 0, 2, 12, 15) or SPI flash pins (GPIO 6 to 11) to solenoid lock MOSFET outputs so lockers never pulse open during power-on or reset.

  - Note input-only pins (GPIO 34, 35, 36, 39) lack internal pull-ups; if used for reed switches, document external 10K pull-up resistors, otherwise prefer pins supporting `INPUT_PULLUP`.

  - Use hardware VSPI for MFRC522. Bench OLED intentionally swaps conventional ESP32 I2C pins: SDA 22, SCL 21. Use U8g2 with `OLED_USE_SSD1306=0` for SH1106, `1` for SSD1306; all signal logic and bus pull-ups must be 3.3 V.



## Verification and Git Hygiene

- Run tests: `pytest -v`
- If host Python is unavailable, execute Python, pytest, and scripts inside Docker using `docker compose run --rm web ...` (for example, `docker compose run --rm test pytest -v` or `docker compose run --rm test python scripts/parse_catalog.py`). Catalogue parsing needs `pdfplumber`, which ships in the `test` image only.

- Start stack: `docker compose up -d --build`

- CI: two workflows (push / PR / manual, read-only permissions, superseded runs cancelled, per-job timeouts). `.github/workflows/tests.yml` runs three jobs: `unit` (SQLite suite + `compileall`), `postgres` (migrations on an empty `postgres:17-alpine` service DB, then the concurrency suite) and `image` (runtime build asserts `pytest` is absent). `.github/workflows/firmware.yml` is path-filtered to `firmware/**` and compiles `esp32_locker` + `calibrate_load` with Arduino CLI, ESP32 core 3.3.12 and MFRC522/U8g2/HX711/ArduinoJson from `config.example.h`; its cache includes `~/.cache/arduino` (build cache) — without that every run is a cold multi-minute ESP32 compile.

- Never commit `.env`, real credentials, or local database files. Keep `.env.example` synced with all config keys.
- Versioning: the repository-root `VERSION` file is the single source of truth (shown in `/health` and the footer via `app/version.py`); keep `firmware/esp32_locker/version.h` in step. To cut a release bump both, add a `CHANGELOG.md` entry, commit, then `git tag -a v<version> -m "v<version>"`.

