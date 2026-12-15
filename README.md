# FTKEK Smart Locker Component Bank

An end-to-end university electronics component bank combining a mobile-first Flask web portal, PostgreSQL inventory tracking, mandatory circuit schematic review, and an ESP32 RFID smart locker controller.

Students browse available lab components, upload their circuit schematic at checkout, and register their RFID card directly at Locker `L01`. Lecturers review and approve or reject requests online. Lab staff pack approved parts into the locker, monitor bay status live, and open the bay anytime for supervised maintenance.

> **Project Status:** The web application, PostgreSQL schema, schematic upload volume, and automated test suites are verified in Docker. Physical locker bench commissioning and deployment on Raspberry Pi 5 hardware remain pending; you can run and test the entire web portal and automated workflows locally without an ESP32.

---

## Key Features

- **Role-Based Web Portals (Student, Lecturer, Staff):** Clean, mobile-first interface with Light and Dark themes, keyboard accessibility, and no-JavaScript form fallbacks.
- **Self-Service Student RFID Registration:** Verified students without a linked card can open a 60-second registration window from the **RFID Card** page and tap their card at `L01` to bind it automatically without unlocking the door. A student who has just verified their email is signed in and sent straight to that page, and the verification email tells them to find locker `L01` first. Staff handle card replacements and removals.
- **Mandatory Schematic Upload & Review:** Checkout requires one circuit schematic (`PDF`, `PNG`, `JPEG`, or `WebP`, up to 10 MiB). Files are validated by content signature, saved in a private Docker volume outside `static/`, and accessible only to the owning student, assigned lecturer, and eligible staff.
- **Sequenced Door-Cycle Verification:** The ESP32 controller tracks physical lock feedback (`OPEN` sequence 1 followed by `CLOSED` sequence 2). A completed door cycle, rather than a card tap alone, advances loading and student collection.
- **Anytime Staff Maintenance & Fault Clearance:** Eligible staff cards can open a healthy, locked `L01` for maintenance (online or offline with NVS audit receipts) without modifying active orders or stock. Unauthorized unlocks latch an inspection fault; securing the bay releases it once the controller reports healthy and closed, and every breach stays in the audit log.
- **Portal Fallback & Load-Cell Controls (Staff):** When a staff card or the RFID reader cannot be used, **Live Lockers** can queue a one-time **Open bay** unlock (audited, 5-second pulse, delivered on the next heartbeat). It runs the same staff-maintenance cycle as a card tap (no session, no breach, no countdown). The same card toggles the advisory weight check per bay and runs a two-step load-cell calibration (tare, then apply a known mass) stored on the controller in NVS. Load-cell settings never affect unlock, fault or breach logic.
- **Multi-Bay Ready Architecture:** The backend supports four bays (`L01` to `L04`). On the single-bay bench, only `L01` is commissioned by default while `L02` to `L04` stay blocked from assignment until physical hardware is wired.

---

## System Architecture

```text
+-----------------------------------+        HTTP + API Key (LAN)        +-------------------------------+
|  Browser (Phone / Laptop)         |                                    |  ESP32 DevKit V1 (Locker L01) |
|  Student | Lecturer | Staff UI    |                                    |  - MFRC522 RFID Reader        |
+-----------------+-----------------+                                    |  - SH1106/SSD1306 OLED        |
                  | HTTP / HTTPS                                         |  - Relay + 12V Solenoid Lock  |
                  v                                                      |  - Lock Status Switch         |
+-----------------------------------+ <--------------------------------> |  - HX711 Load Cell (Advisory) |
|  Flask + Gunicorn (Docker: web)   |     /api/esp32/rfid-scan           |  - Passive Buzzer             |
|  - Jinja Templates & REST API     |     /api/esp32/door-event          +-------------------------------+
|  - Background Email Outbox Worker |     /api/esp32/status
+--------+----------------+---------+
         |                |
         v                v
+----------------+  +---------------------------+      +-------------------------+
| PostgreSQL 16  |  | Private Docker Volume     |      | Mailpit (Local Dev) or  |
| (Docker: db)   |  | /app/instance/uploads/    |      | Real SMTP Relay (Prod)  |
| Alembic Schema |  | schematics                |      +-------------------------+
+----------------+  +---------------------------+
```

---

## Hardware Bill of Materials (One Bench Bay)

| Quantity | Component | Notes |
| --- | --- | --- |
| 1 | ESP32 DevKit V1 | Classic ESP32 (Arduino-ESP32 3.3.7) |
| 1 | MFRC522 13.56 MHz RFID Reader + Cards | 3.3 V power only (never 5 V) |
| 1 | 128x64 I2C OLED Display | SH1106 (default) or SSD1306 at `0x3C` |
| 1 set | HX711 Amplifier + Load Cell | Advisory weight checks |
| 1 | 12 V DC Fail-Secure Solenoid Lock | Must include isolated dry-contact status switch |
| 1 set | 3.3 V Relay Module + Flyback Diode | Contacts rated for DC inductive load |
| 1 | Fused 12 V DC Power Supply | Separate from ESP32 USB/3.3 V rail |
| 1 | Passive Buzzer | With transistor driver if required |

See [docs/deployment.md](docs/deployment.md) for full wiring tables, electrical safety rules, firmware flashing, and HX711 calibration.

---

## Quick Start (Local Testing in 5 Minutes)

You can test the full portal locally on **Windows**, **Linux**, or **macOS** using Docker. No ESP32 hardware is required for web testing.

### 1. Prerequisites

- **Git**
- **Windows:** [Docker Desktop](https://www.docker.com/products/docker-desktop/) installed and running in **Linux containers (WSL 2)** mode.
- **Linux / Raspberry Pi:** Docker Engine + Docker Compose v2 plugin (`docker compose version`).

### 2. Clone the Repository

```sh
git clone [https://github.com/ahmadluqmanpl/smart-locker-component-bank.git](https://github.com/ahmadluqmanpl/smart-locker-component-bank.git)
cd smart-locker-component-bank
```

### 3. Create `.env` and Generate Credentials

Copy the template file (never commit `.env` to Git):

**Windows (PowerShell):**
```powershell
Copy-Item .env.example .env
```

**Linux / macOS:**
```sh
cp .env.example .env
```

Open `.env` and replace the three required secret placeholders (`SECRET_KEY`, `POSTGRES_PASSWORD`, and `ESP32_API_KEY`) with freshly generated random strings. The app rejects placeholder credentials on startup.

Generate three strong random keys in one step:

**Windows (PowerShell):**
```powershell
1..3 | ForEach-Object { $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); ($b \vert{} ForEach-Object {$_.ToString("x2") }) -join "" }
```

**Linux / macOS (Bash):**
```sh
openssl rand -hex 32 && openssl rand -hex 24 && openssl rand -hex 32
```

Paste the generated values into `.env` for:
- `SECRET_KEY` (first key)
- `POSTGRES_PASSWORD` (second key)
- `ESP32_API_KEY` (third key)

Leave the Mailpit defaults (`SMTP_HOST=mailpit`, `SMTP_PORT=1025`, `SMTP_USE_TLS=false`, `SMTP_USE_SSL=false`) and `COMMISSIONED_LOCKERS=L01` as-is for local testing.

*(Optional)* To create ready-to-use demo accounts for quick local testing, also set these two lines in `.env`:
```env
ENABLE_DEMO_SEED=true
DEMO_PASSWORD=YourStrongLocalDemoPass123!
```
*(Never enable `ENABLE_DEMO_SEED` on a shared or production server. See [docs/deployment.md](docs/deployment.md) to create a clean staff account without demo data.)*

### 4. Start Services, Migrate Database, and Seed Data

Run these commands from the project root (works on both Windows PowerShell and Linux/macOS):

```sh
docker compose config --quiet
docker compose up -d --wait db mailpit
docker compose build web
docker compose run --rm --no-deps web python -m alembic upgrade head
docker compose run --rm --no-deps web python seed.py
docker compose up -d --wait web
```

### 5. Verify It Works

- **Web Portal:** Open `http://localhost:5000`
- **Database Health Check:** Open `http://localhost:5000/health` (should return HTTP 200)
- **Local Email Inbox (Mailpit):** Open `http://localhost:8025` to view registration verification codes, approval emails, and pickup alerts.

### 6. Run the Automated Tests

```sh
# Standard unit & application suite
docker compose run --rm test python -m pytest -v

# PostgreSQL concurrency & integration suite (disposable test stack only)
docker compose run --rm -e RUN_PG_CONCURRENCY_TESTS=true test python -m pytest -v -m postgres tests/integration/postgres
```

**Continuous integration:** two GitHub Actions workflows run on every push and pull request (both can be started manually with *Run workflow*).

[`.github/workflows/tests.yml`](.github/workflows/tests.yml):

| Job | What it does |
| --- | --- |
| `unit` | installs `requirements-dev.txt`, byte-compiles the sources, runs the SQLite suite |
| `postgres` | starts `postgres:17-alpine`, applies every migration to an empty database, then runs the concurrency suite |
| `image` | builds the `runtime` Docker target and asserts that `pytest` is **not** importable in it |

[`.github/workflows/firmware.yml`](.github/workflows/firmware.yml) runs only when `firmware/**` (or the workflow file) changes: installs Arduino CLI, ESP32 core 3.3.12 and the four libraries, copies `config.example.h` to `config.h`, and compiles `firmware/esp32_locker` plus `firmware/calibrate_load`. It caches the core, the libraries and arduino-cli's build cache (`~/.cache/arduino`), so warm builds take about 30 s per sketch instead of a multi-minute cold compile.

---

## Full Documentation

For detailed step-by-step instructions, see **[docs/deployment.md](docs/deployment.md)**:
- Complete `.env` credential reference and how to obtain SMTP credentials
- Dedicated deployment guides for **Windows**, **Linux**, and **Raspberry Pi 5 (64-bit ARM64)**
- Production HTTPS reverse proxy setup and non-demo first-staff account provisioning
- ESP32 pin wiring, `config.h` setup, `arduino-cli` flashing (`FlashMode=dio,FlashFreq=40`), and HX711 calibration
- Paired database + schematic backup/restore and the hardware bench commissioning checklist

---

## Versioning

The repository-root [`VERSION`](VERSION) file is the single source of truth for the application version (currently `1.1.0`). `app/version.py` reads it, the page footer shows `v1.1.0`, and `GET /health` includes it:

```json
{"status": "ok", "database": "ready", "version": "1.1.0"}
```

To cut a release:

1. Bump `VERSION` (semantic versioning: `MAJOR.MINOR.PATCH`).
2. Add the matching `## [x.y.z] - YYYY-MM-DD` entry to [`CHANGELOG.md`](CHANGELOG.md).
3. Commit both, then tag the commit: `git tag -a vx.y.z -m "vx.y.z"`.
4. Push the branch and tags: `git push && git push --tags`.

The controller firmware carries its own `FIRMWARE_VERSION` in `firmware/esp32_locker/version.h`; it is printed at boot and shown in the serial `p` output. Release history lives in [`CHANGELOG.md`](CHANGELOG.md).

---

## License

Copyright (c) 2026 FTKEK Smart Locker Component Bank Team, Universiti Teknikal Malaysia Melaka (UTeM). All Rights Reserved.

This repository is provided under a **Proprietary Academic Source-Available License** (see [LICENSE](LICENSE)). Viewing, cloning, and local non-commercial evaluation are permitted; redistribution, republishing, commercial use, or distribution of derivative works without prior written permission is prohibited.