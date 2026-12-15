# Complete Deployment, Configuration, and Hardware Commissioning Guide

This guide walks a first-time operator from a fresh clone to a running deployment on **Windows**, **Linux**, or **Raspberry Pi 5**, followed by **ESP32 hardware wiring, firmware flashing, backup/restore, and bench commissioning**.

> **Hardware Status:** The Docker web stack, PostgreSQL migrations, schematic upload volume, and automated tests are verified. Physical locker bench checks and deployment on Raspberry Pi 5 hardware remain pending. Always complete the unloaded bench checklist in Section 9 before energizing a 12 V lock coil or loading components.

## Table of Contents

1. [Understanding Credentials and `.env` Configuration](#1-understanding-credentials-and-env-configuration)
2. [Deploying on Windows (Local Development and Testing)](#2-deploying-on-windows-local-development-and-testing)
3. [Deploying on Linux (Ubuntu / Debian / Shared Lab Server)](#3-deploying-on-linux-ubuntu--debian--shared-lab-server)
4. [Deploying on Raspberry Pi 5 (64-bit ARM64)](#4-deploying-on-raspberry-pi-5-64-bit-arm64)
5. [Creating Accounts (Demo Mode vs. Clean First-Staff Provisioning)](#5-creating-accounts-demo-mode-vs-clean-first-staff-provisioning)
6. [ESP32 Hardware Wiring, Firmware Build, and Calibration](#6-esp32-hardware-wiring-firmware-build-and-calibration)
7. [Locker Operations, Staff Maintenance, and Fault Clearance](#7-locker-operations-staff-maintenance-and-fault-clearance)
8. [Paired Backup, Restore, and Safe Upgrades](#8-paired-backup-restore-and-safe-upgrades)
9. [End-to-End Acceptance and Hardware Commissioning Checklist](#9-end-to-end-acceptance-and-hardware-commissioning-checklist)
10. [Troubleshooting Common First-Time Issues](#10-troubleshooting-common-first-time-issues)

---

## 1. Understanding Credentials and `.env` Configuration

Every runtime secret and deployment setting lives in a private `.env` file in the repository root (created by copying `.env.example`). Never commit `.env` to Git or share it in screenshots or logs.

### 1.1 How to Generate Strong Random Secrets

The application refuses to start in production (and warns or rejects placeholders) if you leave sample keys untouched. Generate **three separate random keys** for `SECRET_KEY`, `POSTGRES_PASSWORD`, and `ESP32_API_KEY`:

**Option A: Windows PowerShell (no extra tools required)**
```powershell
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
foreach ($name in @("SECRET_KEY", "POSTGRES_PASSWORD", "ESP32_API_KEY")) {
    $bytes = New-Object byte[] 32
    $rng.GetBytes($bytes)
    $hex = ($bytes | ForEach-Object { $_.ToString("x2") }) -join ""
    Write-Output "$name=$hex"
}
```

**Option B: Linux, macOS, or Raspberry Pi (OpenSSL)**
```sh
printf "SECRET_KEY=%s\nPOSTGRES_PASSWORD=%s\nESP32_API_KEY=%s\n" \
  "$(openssl rand -hex 32)" \
  "$(openssl rand -hex 24)" \
  "$(openssl rand -hex 32)"
```

**Option C: Any OS with Python 3**
```sh
python3 -c "import secrets; print('SECRET_KEY=' + secrets.token_hex(32)); print('POSTGRES_PASSWORD=' + secrets.token_urlsafe(24)); print('ESP32_API_KEY=' + secrets.token_hex(32))"
```

*(Note: If you use `POSTGRES_PASSWORD` inside connection URLs, pure hex strings from Option A or Option B avoid special URL characters like `@`, `:`, or `/` that can break connection strings.)*

### 1.2 Complete `.env` Variable Reference

Variables are grouped into what you **must configure** and what you can normally **leave at defaults**.

#### A. Core App, Security, and Database

| Variable | Template Default | How to Configure |
| --- | --- | --- |
| `APP_ENV` | `development` | Use `development` locally, or `production` on a shared host to enable strict secret and SMTP startup checks. |
| `SECRET_KEY` | `replace-with-random-secret` | **Must change.** Generate with Section 1.1. Signs session cookies, CSRF tokens, and verification links. |
| `APP_BASE_URL` | `http://localhost:5000` | Public browser origin used inside email links. Set to your real `https://` URL in production. |
| `SESSION_COOKIE_SECURE` | `false` | Keep `false` on local HTTP; set `true` when serving over HTTPS in production. |
| `SESSION_COOKIE_SAMESITE` | `Lax` | Cookie SameSite policy. Keep `Lax`. |
| `TRUST_PROXY_HEADERS` | `false` | Set `true` only when Flask sits behind the Nginx/Caddy reverse proxy in Section 3.3; otherwise every client IP becomes `127.0.0.1` and the login rate limit becomes a global 10 requests/minute. |
| `POSTGRES_DB` | `component_bank` | PostgreSQL database name. |
| `POSTGRES_USER` | `component_bank` | PostgreSQL database username. |
| `POSTGRES_PASSWORD` | `replace-with-local-password` | **Must change.** Generate with Section 1.1. Must stay fixed once the PostgreSQL data volume is initialized. |
| `DATABASE_URL` | *(commented out)* | Optional override if running outside Docker Compose. Use your real PostgreSQL password (percent-encoded if it contains special characters). |
| `SCHEMATIC_UPLOAD_DIR` | *(commented out)* | Optional path outside Docker Compose. Compose mounts its private `schematic_uploads` volume automatically at `/app/instance/uploads/schematics`. |

#### B. Email, Outbox Worker, and Auth Limits

| Variable | Template Default | How to Configure |
| --- | --- | --- |
| `SMTP_HOST` | `mailpit` | Use `mailpit` for local development, or your real SMTP relay hostname in production. |
| `SMTP_PORT` | `1025` | `1025` (Mailpit), `587` (STARTTLS), or `465` (implicit TLS/SSL). |
| `SMTP_USERNAME` | *(empty)* | Leave empty for Mailpit. Set to your SMTP account username in production if required. |
| `SMTP_PASSWORD` | *(empty)* | Leave empty for Mailpit. Set to your SMTP password or App Password in production if required. |
| `SMTP_USE_TLS` | `false` | Set `true` for STARTTLS (usually port `587`). Never enable both `SMTP_USE_TLS` and `SMTP_USE_SSL`. |
| `SMTP_USE_SSL` | `false` | Set `true` for implicit TLS (usually port `465`). Leave `false` if using `SMTP_USE_TLS=true`. |
| `SMTP_TIMEOUT_SECONDS` | `5` | Timeout (seconds) for outbound SMTP connections. |
| `MAIL_FROM` | `component-bank@example.invalid` | Sender address for outgoing emails. Use a verified/approved sender address in production. |
| `EMAIL_MAX_ATTEMPTS` | `5` | Maximum delivery retries per queued outbox message. |
| `EMAIL_RETRY_SECONDS` | `60` | Delay (seconds) before retrying a failed email delivery. |
| `EMAIL_LEASE_SECONDS` | `60` | Worker lease window (seconds) preventing duplicate sends from the outbox. |
| `EMAIL_DISPATCHER_ENABLED` | `true` | Runs the background email outbox dispatcher inside the web container. |
| `VERIFICATION_TOKEN_SECONDS` | `3600` | Lifetime (seconds) of email verification tokens (default: 1 hour). |
| `VERIFICATION_RESEND_SECONDS` | `60` | Cooldown (seconds) before a user can request another verification email. |
| `AUTH_RATE_LIMIT` | `10/minute` | Attempts per 60-second window on authentication endpoints. Accepts the historical `N/minute` form or a plain count (`10`). |

#### C. ESP32 Hardware and Scheduler Settings

| Variable | Template Default | How to Configure |
| --- | --- | --- |
| `ESP32_API_KEY` | `replace-with-random-device-key` | **Must change.** Generate with Section 1.1 and copy the exact same value into `firmware/esp32_locker/config.h`. |
| `ESP32_DEVICE_ID` | `FTKEK-ESP32-01` | Device identifier. Must match `DEVICE_ID` in `firmware/esp32_locker/config.h`. |
| `COMMISSIONED_LOCKERS` | `L01` | Comma-separated wired bay codes allowed for assignment (empty disables new bay assignments). |
| `ESP32_READER_LOCKER_ID` | `L01` | Physical reader bay for `ESP32_DEVICE_ID` (used when legacy scans omit `locker_id`). Must match `ACTIVE_LOCKER_ID` in `config.h`. |
| `ESP32_MAX_BODY_BYTES` | `4096` | Maximum allowed JSON payload size (bytes) from the ESP32 controller. |
| `ESP32_RATE_LIMIT` | `240` | Rate limit ceiling for incoming ESP32 API requests. |
| `UNLOCK_DURATION_MS` | `1500` | Server-requested relay pulse length (ms). Must not exceed `MAX_UNLOCK_MS` (`3000`) in `config.h`. |
| `AUTHORIZATION_WINDOW_SECONDS` | `30` | Seconds a student or staff member has to open the bay after a grant. Must match `AUTHORIZATION_WINDOW_MS` (`30000`) in `config.h`; for example a bench whose door needs a push uses 120 and `120000`. |
| `SCHEDULER_ENABLED` | `true` | Enables background jobs for pickup expiry and periodic maintenance tasks. |

#### D. Disposable Local Demo and Test Fixtures (Keep Off in Production)

| Variable | Template Default | How to Configure |
| --- | --- | --- |
| `ENABLE_DEMO_SEED` | `false` | Set `true` only on a local disposable setup to create synthetic demo accounts when running `seed.py`. |
| `DEMO_PASSWORD` | `replace-with-demo-password` | Password applied to seeded demo accounts when `ENABLE_DEMO_SEED=true`. Replace with a unique local value if enabled. |
| `SEED_STAFF_NAME` | `Demo Staff` | Display name for the seeded demo staff account. |
| `SEED_STAFF_ID` | `DEMO-STAFF-001` | Institutional ID for the seeded demo staff account. |
| `SEED_STAFF_EMAIL` | `staff@example.com` | Synthetic email for the seeded demo staff account. Must pass email validation, so a reserved TLD such as `.invalid` cannot be used: the account would log in but never receive a password reset. |
| `ENABLE_TEST_LECTURER` | `false` | Optional local fixture flag for a non-institutional test lecturer account. Keep `false` in production. |
| `TEST_LECTURER_EMAIL` | *(empty)* | Set an explicit email address outside `@utem.edu.my` only if enabling `ENABLE_TEST_LECTURER=true`. |

### 1.3 How to Obtain SMTP Email Credentials

- **Local Development (Mailpit, zero setup):** Keep `SMTP_HOST=mailpit`, `SMTP_PORT=1025`, `SMTP_USE_TLS=false`, `SMTP_USE_SSL=false`, and empty username/password. Mailpit catches every outgoing email locally and displays it at `http://localhost:8025` without sending anything to the Internet.
- **Production / Shared Lab Server (Real SMTP):**
  - **University / Organization Relay:** Ask your IT administrator for the SMTP host, port (`587` or `465`), an approved `MAIL_FROM` address, and service credentials.
  - **Transactional Email Providers (Brevo, Resend, Mailgun, Postmark, Amazon SES):** Create a free or lab account, verify your sender domain or email address, generate an SMTP key/password in the provider dashboard, and enter the host, port (`587` with `SMTP_USE_TLS=true`), username, and password into `.env`.
  - **Gmail (Small Lab Testing Only):** Enable 2-Step Verification on a dedicated lab Google account, generate a 16-character **App Password** under Google Account Security, and set `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_USE_TLS=true`, `SMTP_USE_SSL=false`, `SMTP_USERNAME=<lab-gmail>`, and `SMTP_PASSWORD=<16-char-app-password>`.

### 1.4 Finding Your Host LAN IP Address (For Phone Testing and ESP32)

The ESP32 and phones on your Wi-Fi network cannot reach `localhost`. Find your host machine's local IPv4 address:

- **Windows (PowerShell):** Run `ipconfig` and look for `IPv4 Address` under your active Wi-Fi or Ethernet adapter (for example `192.168.1.20`).
- **Linux / Raspberry Pi:** Run `hostname -I` and use the first LAN IPv4 address.

Use `http://<YOUR_LAN_IP>:5000` when opening the portal from your phone or setting `SERVER_BASE_URL` in the ESP32 `config.h`.

---

## 2. Deploying on Windows (Local Development and Testing)

### 2.1 Prerequisites

1. Install **Git for Windows** (`https://git-scm.com/download/win`).
2. Install **Docker Desktop for Windows** (`https://www.docker.com/products/docker-desktop/`).
3. Open Docker Desktop, wait until the bottom-left status says **Engine running**, and ensure it is using **Linux containers with WSL 2** (the default).
4. Verify Docker works in PowerShell:
   ```powershell
   docker --version
   docker compose version
   ```

### 2.2 Step-by-Step Setup (PowerShell)

1. **Clone the project:**
   ```powershell
   git clone [https://github.com/ahmadluqmanpl/smart-locker-component-bank.git](https://github.com/ahmadluqmanpl/smart-locker-component-bank.git)
   cd smart-locker-component-bank
   ```

2. **Create your private `.env` file:**
   ```powershell
   if (-not (Test-Path .env)) { Copy-Item .env.example .env }
   ```
   Generate secrets using Option A in Section 1.1, open `.env` in Notepad or VS Code (`notepad .env`), and paste your generated values into `SECRET_KEY`, `POSTGRES_PASSWORD`, and `ESP32_API_KEY`. Keep the Mailpit defaults and `COMMISSIONED_LOCKERS=L01`.

3. **Validate Compose configuration and start PostgreSQL + Mailpit:**
   ```powershell
   docker compose config --quiet
   docker compose up -d --wait db mailpit
   ```

4. **Build the web container, apply database migrations, and seed the catalogue:**
   ```powershell
   docker compose build web
   docker compose run --rm --no-deps web python -m alembic upgrade head
   docker compose run --rm --no-deps web python -m alembic current
   docker compose run --rm --no-deps web python seed.py
   ```
   Confirm `alembic current` prints `e64afe0d81c2 (head)` (or matches `python -m alembic heads`).

5. **Start the web portal:**
   ```powershell
   docker compose up -d --wait web
   docker compose ps
   ```

6. **Verify everything is running:**
   - Open `http://localhost:5000` in your browser.
   - Open `http://localhost:5000/health` and confirm HTTP 200.
   - Open `http://localhost:8025` to view Mailpit's web inbox.

### 2.3 Connecting an ESP32 or Phone to Your Windows Host (Optional)

If you want your phone or ESP32 on the same Wi-Fi network to reach your Windows laptop on port `5000`:
1. Ensure your Wi-Fi network profile in Windows Settings is set to **Private** (not Public).
2. Allow inbound TCP port `5000` on Private networks in Windows Defender Firewall (run PowerShell as Administrator):
   ```powershell
   New-NetFirewallRule -DisplayName "Smart Locker Dev TCP 5000" -Direction Inbound -Protocol TCP -LocalPort 5000 -Profile Private -Action Allow
   ```
3. Do not expose your Windows development stack or Mailpit to untrusted public networks.

---

## 3. Deploying on Linux (Ubuntu / Debian / Shared Lab Server)

### 3.1 Prerequisites

Install Git, Docker Engine, and the Docker Compose v2 plugin on Ubuntu/Debian:

```sh
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
curl -fsSL [https://get.docker.com](https://get.docker.com) | sudo sh
sudo usermod -aG docker "$USER"
```

Log out and log back in (or run `newgrp docker`) so your user can run `docker` without `sudo`. Verify with `docker compose version`.

### 3.2 Local / Isolated Linux Setup

```sh
git clone [https://github.com/ahmadluqmanpl/smart-locker-component-bank.git](https://github.com/ahmadluqmanpl/smart-locker-component-bank.git)
cd smart-locker-component-bank
umask 077
test -e .env || cp .env.example .env
```

Generate secrets using Option B in Section 1.1 and edit `.env` (`nano .env`), then restrict permissions:

```sh
chmod 600 .env
```

Start the stack, migrate, and seed:

```sh
docker compose config --quiet
docker compose up -d --wait db mailpit
docker compose build web
docker compose run --rm --no-deps web python -m alembic upgrade head
docker compose run --rm --no-deps web python -m alembic current
docker compose run --rm --no-deps web python seed.py
docker compose up -d --wait web
curl -fsS [http://127.0.0.1:5000/health](http://127.0.0.1:5000/health)
```

### 3.3 Hardening for a Shared or Production Linux Server

Before letting real students or lecturers use a shared server, apply these production rules:

1. **Production `.env` settings:**
   - Set `APP_ENV=production`
   - Set `APP_BASE_URL=https://<your-domain-or-lab-hostname>`
   - Set `SESSION_COOKIE_SECURE=true`
   - Set `ENABLE_DEMO_SEED=false` and remove/clear `DEMO_PASSWORD`
   - Configure real SMTP credentials (`SMTP_HOST`, `SMTP_PORT`, `MAIL_FROM`, and exactly one of `SMTP_USE_TLS=true` or `SMTP_USE_SSL=true`).
   - Never run `docker compose config` without `--quiet` in shared logs because it prints resolved environment secrets.

2. **Bind Flask to loopback and disable Mailpit:**
   Create an ignored `docker-compose.override.yml` in the project root (requires Docker Compose v2.24.4 or newer):
   ```yaml
   services:
     web:
       ports: !override
         - '127.0.0.1:5000:5000'
     mailpit:
       ports: !reset []
   ```
   Start only `db` and `web` (never Mailpit):
   ```sh
   docker compose up -d --wait db
   docker compose build web
   docker compose run --rm --no-deps web python -m alembic upgrade head
   docker compose run --rm --no-deps web python seed.py
   docker compose up -d --wait web
   ```
   Keep the single Gunicorn worker deployment so the background email outbox and scheduler ownership assumptions remain valid.

3. **Reverse Proxy & TLS (Nginx or Caddy):**
   - Terminate HTTPS in front of `http://127.0.0.1:5000`.
   - Set `TRUST_PROXY_HEADERS=true` so Flask reads the client IP from the proxy instead of seeing `127.0.0.1`; otherwise the login rate limit is shared by every user.
   - Allow request bodies of **at least 11 MiB** (for example `client_max_body_size 11m;` in Nginx) so 10 MiB schematic uploads are not rejected with HTTP 413.
   - **Protect `/api/esp32/`:** Do not expose `/api/esp32/` on the public Internet. Because the current ESP32 sketch uses HTTP, either restrict `/api/esp32/` to a private lab VLAN listener or terminate TLS internally on the locker subnet.
   - Keep PostgreSQL private on the internal Docker network with no host port published.

---

## 4. Deploying on Raspberry Pi 5 (64-bit ARM64)

> **Status:** The Docker images in `docker-compose.yml` support `arm64`, and the commands below mirror standard Linux deployment. Final validation on a physical Raspberry Pi 5 remains pending.

### 4.1 Prerequisites

1. Flash **Raspberry Pi OS (64-bit)** (Bookworm or newer) onto a reliable microSD card or NVMe SSD.
2. Confirm 64-bit architecture via SSH:
   ```sh
   uname -m
   ```
   This must print `aarch64`. (32-bit `armv7l` is not supported.)
3. Reserve a static DHCP lease for the Pi on your router (or assign a LAN DNS name) so the ESP32 `SERVER_BASE_URL` never breaks after a router reboot.
4. Install Git, Docker Engine, and Compose v2:
   ```sh
   sudo apt-get update && sudo apt-get upgrade -y
   sudo apt-get install -y ca-certificates curl git
   curl -fsSL [https://get.docker.com](https://get.docker.com) | sudo sh
   sudo usermod -aG docker "$USER"
   ```
   Log out and back in so the `docker` group applies.

### 4.2 Deploy the Stack on Raspberry Pi 5

```sh
git clone [https://github.com/ahmadluqmanpl/smart-locker-component-bank.git](https://github.com/ahmadluqmanpl/smart-locker-component-bank.git)
cd smart-locker-component-bank
umask 077
cp .env.example .env
```

Generate fresh secrets (never copy a `.env` file from your Windows laptop):

```sh
printf "SECRET_KEY=%s\nPOSTGRES_PASSWORD=%s\nESP32_API_KEY=%s\n" \
  "$(openssl rand -hex 32)" \
  "$(openssl rand -hex 24)" \
  "$(openssl rand -hex 32)"
```

Edit `.env` (`nano .env`) with your generated keys, your Pi's LAN address or HTTPS hostname in `APP_BASE_URL`, your SMTP settings, and `COMMISSIONED_LOCKERS=L01`. If placing a reverse proxy on the Pi, add `docker-compose.override.yml` from Section 3.3. Then bring up the stack:

```sh
chmod 600 .env
docker compose config --quiet
docker compose up -d --wait db
docker compose build web
docker compose run --rm --no-deps web python -m alembic upgrade head
docker compose run --rm --no-deps web python -m alembic current
docker compose run --rm --no-deps web python seed.py
docker compose up -d --wait web
docker compose ps
curl -fsS [http://127.0.0.1:5000/health](http://127.0.0.1:5000/health)
```

Allow inbound access only from your controlled lab LAN. Do not port-forward Flask or `/api/esp32/` directly to the public Internet.

---

## 5. Creating Accounts (Demo Mode vs. Clean First-Staff Provisioning)

By default, `python seed.py` populates only the component catalogue and locker bays (`L01` to `L04`). It creates **no user accounts**.

### Option A: Disposable Local Demo Accounts (Local Testing Only)

For quick local evaluation with Mailpit:
1. Set `ENABLE_DEMO_SEED=true` and `DEMO_PASSWORD=<strong-local-password>` in `.env`.
2. Run:
   ```sh
   docker compose run --rm --no-deps web python seed.py
   ```
3. Demo accounts use synthetic addresses and do not bind RFID cards. Keep Mailpit active and never use demo seeding on a shared server.

### Option B: Provision the First Staff Account Without Demo Seeding (Recommended for Real Labs)

With migrations applied and `ENABLE_DEMO_SEED=false`, run an interactive Flask shell from a trusted terminal:

```sh
docker compose run --rm --no-deps web flask --app app shell
```

Paste the block below into the shell and enter the staff details at the interactive prompts (so passwords never enter shell history or files):

```python
exec('''
from getpass import getpass
from app.extensions import db
from app.models import Role, User, now
from app.services.security import valid_email
name = input("Staff full name: ").strip()
identity = input("Staff ID: ").strip()
email = input("Verified staff email: ").strip().lower()
password = getpass("Password: ")
confirmation = getpass("Confirm password: ")
if not (0 < len(name) <= 160 and 0 < len(identity) <= 64 and valid_email(Role.STAFF, email)):
    raise ValueError("Invalid staff details")
if not (8 <= len(password) <= 256 and password == confirmation):
    raise ValueError("Passwords must match and be 8 to 256 characters")
if db.session.scalar(db.select(User.id).filter((User.email == email) | (User.institutional_id == identity))) is not None:
    raise ValueError("Email or ID already exists")
user = User(full_name=name, institutional_id=identity, email=email, role=Role.STAFF, email_verified_at=now())
user.set_password(password)
db.session.add(user)
db.session.commit()
print("Staff account created")
''', {})
```

Type `exit()` to leave the shell, sign in on the portal under the **Staff** role, and use **Accounts & RFID** to manage additional staff accounts or bind staff RFID cards. Reconcile the seeded stock counts against physical lab inventory before opening the system to students.

---

## 6. ESP32 Hardware Wiring, Firmware Build, and Calibration

### 6.1 Electrical and Pin Wiring Table

| Device / Function | ESP32 GPIO | Wiring and Safety Requirement |
| --- | ---: | --- |
| MFRC522 SCK / MISO / MOSI | 18 / 19 / 23 (defaults) | Set in `config.h` (`SPI_SCK_PIN` / `SPI_MISO_PIN` / `SPI_MOSI_PIN`). The current bench uses **16 / 2 / 4**. VSPI; power MFRC522 from **3.3 V**, never 5 V |
| MFRC522 CS (SDA) / RST | 5 / 4 (defaults) | Set in `config.h` (`SS_PIN` / `RST_PIN`). The current bench uses **17 / 15**. SPI chip select and reset; IRQ unused |
| SH1106 / SSD1306 OLED SDA / SCL | 22 / 21 | Bench pin swap; U8g2, address `0x3C`, 128x64, native 3.3 V with pull-ups to 3.3 V |
| L01 Relay IN | 13 | 3.3 V-compatible input, active HIGH by default; external inactive bias during reset |
| Built-in Lock Status Switch | 14 | `INPUT_PULLUP`, isolated dry contact to GND; LOW = locked, HIGH = unlocked by default |
| Passive Buzzer | 27 | `tone()` / `noTone()`, driver if required; 2700 Hz ajar, 4000 Hz breach/weight warning |
| HX711 DAT / CLK | 32 / 33 | 3.3 V-compatible logic; load-cell excitation/signal follows HX711 board markings |

**Critical Electrical Safety Rules:**
- Power the 12 V fail-secure solenoid lock from a **separate fused 12 V supply**: `+12 V` to relay `COM`, relay `NO` to coil positive, coil negative to 12 V supply return.
- Install a **flyback diode** directly across the solenoid coil (cathode band to coil positive) to clamp inductive spikes.
- Use relay contacts rated for the DC inductive load, and keep coil return current completely off ESP32 ground traces.
- Never connect 12 V coil power or 5 V logic directly to any ESP32 GPIO pin. The lock status switch pair must be isolated dry contacts.
- Verify `RELAY_ACTIVE_LOW` and `UNLOCKED_IS_LOW` with **12 V coil power disconnected** first. Strapping/flash pins (GPIO 0, 2, 12, 15, and 6 to 11) are never used for lock outputs.

The MFRC522 SPI pins are configurable per unit in `config.h` (`SPI_SCK_PIN`, `SPI_MISO_PIN`, `SPI_MOSI_PIN`, `SS_PIN`, `RST_PIN`); `config.example.h` keeps the reference defaults above and `config.h` is local and gitignored. On the current bench MISO is GPIO 2 and RST is GPIO 15 — both are boot strapping pins. They work on this unit, but move those two first if a board fails to boot or upload.

The firmware maps physical hardware to `ACTIVE_LOCKER_ID="L01"`. Unpopulated `L02` to `L04` always report `UNKNOWN`. A grant for another locker displays its server message on the OLED without pulsing `L01`.

### 6.2 Install Arduino CLI, ESP32 Core, and Libraries

1. Install [Arduino CLI](https://arduino.github.io/arduino-cli/latest/installation/) on Windows or Linux.
2. Add the Espressif ESP32 board index and install the exact verified core and libraries:
   ```sh
   arduino-cli config init
   arduino-cli config add board_manager.additional_urls [https://espressif.github.io/arduino-esp32/package_esp32_index.json](https://espressif.github.io/arduino-esp32/package_esp32_index.json)
   arduino-cli core update-index
   arduino-cli core install esp32:esp32@3.3.7
   arduino-cli lib install "MFRC522@1.4.12" "U8g2@2.36.19" "HX711@0.6.4" "ArduinoJson@7.4.2"
   ```

### 6.3 Configure Private `firmware/esp32_locker/config.h`

Copy the template without overwriting an existing private file (never commit `config.h` to Git):

**Windows (PowerShell):**
```powershell
if (-not (Test-Path firmware/esp32_locker/config.h)) {
    Copy-Item firmware/esp32_locker/config.example.h firmware/esp32_locker/config.h
}
```

**Linux / Raspberry Pi:**
```sh
test -e firmware/esp32_locker/config.h || cp firmware/esp32_locker/config.example.h firmware/esp32_locker/config.h
```

Open `firmware/esp32_locker/config.h` and configure the four sections below.

#### A. Required Network, Server, and Authentication Settings (Must Edit)

| Setting | Template Default | How to Configure |
| --- | --- | --- |
| `WIFI_SSID` | `"YOUR_2_4_GHZ_WIFI_SSID"` | Your **2.4 GHz** Wi-Fi network name. Classic ESP32 boards cannot connect to 5 GHz Wi-Fi. |
| `WIFI_PASSWORD` | `"YOUR_WIFI_PASSWORD"` | Password for the 2.4 GHz Wi-Fi network. |
| `SERVER_BASE_URL` | `"http://<PI_LOCAL_IP>:5000"` | Host LAN URL of your Flask server (see Section 1.4), with **no trailing slash** (for example `http://192.168.1.20:5000`). Do not use `localhost`. |
| `DEVICE_ID` | `"FTKEK-ESP32-01"` | Unique device name. Must exactly match `ESP32_DEVICE_ID` in server `.env`. |
| `ESP32_API_KEY` | `"replace-with-random-device-key"` | Shared secret key. Copy the exact `ESP32_API_KEY` value you generated for server `.env`. |
| `MAINTENANCE_STAFF_UIDS` | `{""}` | Optional offline fallback list of uppercase hex staff RFID UIDs (for example `{"AABBCCDD", "11223344"}`). Leave as `{""}` to match no hardcoded card. Keep every listed card active in **Accounts & RFID** and remove retired cards from both places. |

#### B. Hardware Pins, Display, and Signal Polarity

Keep the default GPIO numbers if you followed the wiring table in Section 6.1. Verify the polarity flags with **12 V lock coil power disconnected** before wiring the solenoid.

| Setting | Default | Purpose |
| --- | --- | --- |
| `OLED_I2C_ADDR` | `0x3C` | I2C address for standard 128x64 OLED modules (change to `0x3D` only if your display uses it). |
| `OLED_USE_SSD1306` | `0` | Display driver selector: `0` for SH1106 (default bench module) or `1` for SSD1306. |
| `SS_PIN`, `RST_PIN` | `5`, `4` | MFRC522 SPI chip-select (`SDA/CS`) and reset pins. |
| `OLED_SDA`, `OLED_SCL` | `22`, `21` | OLED I2C pins (swapped from default 21/22 to match the bench wiring). |
| `RELAY_PIN` | `13` | GPIO driving the locker relay module input (`IN`). |
| `RELAY_ACTIVE_LOW` | `false` | Set `false` for active-HIGH relay modules, or `true` for active-LOW optocoupler relay modules. |
| `LOCK_STATUS_PIN` | `14` | GPIO connected to the isolated lock feedback switch (`INPUT_PULLUP` to GND). |
| `UNLOCKED_IS_LOW` | `false` | Set `false` if locked = `LOW` and unlocked = `HIGH`. Flip to `true` if your lock switch pulls `LOW` when unlocked. |
| `BUZZER_PIN` | `27` | GPIO driving the passive buzzer. |
| `HX711_DAT_PIN`, `HX711_CLK_PIN` | `32`, `33` | HX711 load-cell amplifier data and clock pins. |
| `ACTIVE_LOCKER_ID` | `"L01"` | Locker bay controlled by this ESP32. Must match server `ESP32_READER_LOCKER_ID` and be listed in `COMMISSIONED_LOCKERS`. |

#### C. HX711 Load-Cell and Weight Check Settings (Advisory)

| Setting | Default | Purpose |
| --- | --- | --- |
| `ENABLE_WEIGHT_CHECK` | `true` | Enables advisory weight tracking. Set to `false` only if running without an HX711 attached. |
| `CAL_FACTOR` | `1198.072f` | Signed raw ADC counts per gram. **Always calibrate for your own load cell** using Section 6.5 before trusting weight checks. |
| `WEIGHT_STABLE_GRAMS` | `2.0f` | Maximum reading swing (grams) still treated as steady/settled. |
| `WEIGHT_MIN_CHANGE_GRAMS` | `5.0f` | Minimum weight delta (grams) required to register an item addition or removal instead of sensor noise. |
| `WEIGHT_TOLERANCE_GRAMS` | `5.0f` | Allowed +/- difference (grams) between packed and collected weight before sounding a warning. |
| `WEIGHT_STABLE_MS` | `1500` | Time (ms) readings must remain within `WEIGHT_STABLE_GRAMS` to count as stable. |
| `WEIGHT_SETTLE_MS` | `2500` | Initial settle delay (ms) after the door closes before sampling weight. |
| `WEIGHT_TIMEOUT_MS` | `10000` | Maximum wait (ms) for weight settling before raising an advisory warning. |
| `MAX_WEIGHT_ITEMS` | `16` | Maximum local load-batch weight entries saved in ESP32 NVS (not catalogue SKUs). |

#### D. Timing, Network, and Safety Limits (Keep Defaults Unless Tuning)

| Setting | Default | Purpose |
| --- | --- | --- |
| `HTTP_TIMEOUT_MS` | `5000` | HTTP connect and read timeout (ms) for API calls. |
| `HEARTBEAT_MS` | `15000` | Interval (ms) between idle `/api/esp32/status` heartbeats (server marks offline after 45 s). |
| `WIFI_RECONNECT_MS` | `10000` | Wait time (ms) between background Wi-Fi reconnect attempts. |
| `LOCK_DEBOUNCE_MS` | `250` | Debounce window (ms) to ignore mechanical switch bounce on `LOCK_STATUS_PIN`. |
| `DOOR_AJAR_MS` | `30000` | Time (ms) an unlocked door can remain open before triggering the ajar alert. |
| `AJAR_REPEAT_MS` | `10000` | Repeat interval (ms) for the 2700 Hz ajar reminder beep. |
| `RFID_POLL_MS` | `80` | Delay (ms) between MFRC522 card scans. |
| `RETRY_FIRST_MS`, `RETRY_MAX_MS` | `1000`, `15000` | Initial and maximum retry backoff (ms) for queued NVS door-event delivery. |
| `AUTHORIZATION_WINDOW_MS` | `30000` | Time (ms) after a server grant to open the bay. Must match server `AUTHORIZATION_WINDOW_SECONDS`. |
| `SCAN_MAX_AGE_MS` | `12000` | Maximum age (ms) of a queued scan request before it is dropped as stale. |
| `MAX_UNLOCK_MS` | `3000` | Hard safety ceiling (ms) on relay pulse duration. Rejects larger server grants to protect the solenoid coil from overheating. |

### 6.4 Compile, Upload, and Monitor

1. Plug in the ESP32 via a data-capable USB cable and list serial ports:
   ```sh
   arduino-cli board list
   ```
   Note your port (`COM4`, `COM18`, etc. on Windows; typically `/dev/ttyUSB0` or `/dev/ttyACM0` on Linux). On Linux, add yourself to the `dialout` group (`sudo usermod -aG dialout "$USER"`) if you get permission errors.
2. Close any open Serial Monitor before uploading.
3. Compile, upload, and open Serial Monitor using DIO flash mode at 40 MHz (replace `COM4` with your actual port):
   ```sh
   arduino-cli compile --fqbn esp32:esp32:esp32:FlashMode=dio,FlashFreq=40 firmware/esp32_locker
   arduino-cli upload -p COM4 --fqbn esp32:esp32:esp32:FlashMode=dio,FlashFreq=40 firmware/esp32_locker
   arduino-cli monitor -p COM4 -c baudrate=115200
   ```

### 6.5 HX711 Load-Cell Calibration

1. Keep 12 V lock coil power disconnected. Wire HX711 `DAT` to GPIO 32 and `CLK` to GPIO 33 using 3.3 V logic.
2. Compile and upload `firmware/calibrate_load`:
   ```sh
   arduino-cli compile --fqbn esp32:esp32:esp32:FlashMode=dio,FlashFreq=40 firmware/calibrate_load
   arduino-cli upload -p COM4 --fqbn esp32:esp32:esp32:FlashMode=dio,FlashFreq=40 firmware/calibrate_load
   arduino-cli monitor -p COM4 -c baudrate=115200
   ```
3. Empty the platform, let it settle, then type `t` and press Enter to tare.
4. Place a known reference mass on the platform and enter its weight in grams (for example `100`).
5. Copy the reported signed `counts/gram` value into `CAL_FACTOR` in `firmware/esp32_locker/config.h`, test a second known mass to check consistency, then recompile and re-upload `firmware/esp32_locker`.

**Calibrating from the portal (no re-flash):** sign in as staff and open **Live Lockers**. With the bay online, closed and healthy, click **Calibrate: tare** with the platform empty, then place the known mass and submit **Calibrate: apply mass** with its weight in grams. Both are one-time controller commands: the controller computes the factor, stores it (with the zero point) in NVS, and returns it; the card then shows `Stored factor`. An unknown phone or a re-flash does not lose the calibration. The portal buttons are hidden whenever the bay is not command-ready (offline, faulted, open, in a session, or a command is already pending).

Weight checks are advisory: the firmware records up to 16 load-batch weight deltas in NVS without boot-taring a loaded locker. A mismatch, excess removal, or failed settling triggers a 4000 Hz warning and reports an advisory `weight_warning` badge in Live Lockers without undoing a confirmed door event. In Serial Monitor, send `p` to print local status/weights (no secrets printed) or `c` to clear the local weight warning while locked with no active session.

### 6.6 Serial Console Diagnostics and OLED States

With Serial Monitor open at 115200 baud, these single-letter commands work while the bay is idle:

| Command | Output |
| --- | --- |
| `p` | `locker=L01 unlocked=0 pending=0 fault=0 halted=0`, then `fault_reason=...`, `wifi=<status> ssid=<ssid> ip=<ip> rssi=<dBm>`, `bssid=... channel=...` and the weight block |
| `w` | Wi-Fi scan from the ESP32's point of view: `'SSID' rssi=-42 ch=6 bssid=...`; hidden networks are flagged `(hidden)`. `scan=-2` means the scan could not run this time (for example while the station is reconnecting) — retry. |
| `c` | Clears the local weight warning (locked, no active session) |

`fault_reason` is persisted in NVS (`fault-why`) and survives reboots, so after a fault latch it still tells you why. It is reset to `(none)` when a staff card (or the portal) clears the inspection. `wifi=3` means the controller is associated with the SSID shown; it does **not** mean the server at `SERVER_BASE_URL` is reachable — on the bench the PC may be on a different network or the server IP may have changed.

OLED states (128x64, redrawn every 200 ms; the header shows the locker id, `SMART LOCKER` and Wi-Fi bars, crossed out when offline):

| State | Screen |
| --- | --- |
| Idle | `Present RFID` / `L01 bench` |
| Scan notice | title + detail from the reply (e.g. `COLLECT: L01` / `Open then close`) |
| Denied scan | server reason, e.g. `Card not registered` / `See staff`, held for `DENY_HOLD_MS` (5 s) then back to idle |
| Door open | thick circular countdown arc (4 px, `DOOR_AJAR_MS` = 30 s) with the seconds left in the centre and `Close the door`; after the timeout a flashing `LOCK AJAR!` panel. Session cycles only (load / collect / clearance) |
| Door closed (clean) | `Loading complete` / `Ready for pickup`, `Collection complete` / `Thank you`, `Bay cleared`, `Maintenance complete` for 2.5 s, then idle |
| Staff maintenance window | title, hint and remaining seconds (10x20) |
| Staff maintenance (card tap or portal **Open bay**) | `Staff Maintenance` + `Open locker` / `Close door` — untimed: no countdown ring, no ajar alarm |
| Latch fault / halted | blinking band `Inspection required` + `Tap staff card` |
| Session mismatch | blinking band `Inspection required` + `Check server session` |
| Breach | fast-blinking (320 ms) inverted band `BREACH!` + `Staff tap to clear` |
| Weight warning | blinking band `WEIGHT WARNING` + `Check load weight` |

---

## 7. Locker Operations, Staff Maintenance, and Fault Clearance

### Normal Access, Telemetry, and Door Sequencing
- HTTP requests run in a separate worker with 5-second timeouts so Wi-Fi reconnects never block lock or buzzer monitoring.
- Fresh UUIDs are generated for every scan and physical feedback edge. A two-entry NVS journal stores `OPEN` (sequence 1) and `CLOSED` (sequence 2) in order with bounded retries. Terminal rejections retain the journal, halt delivery, and latch an inspection fault.
- Replays never pulse the relay twice, and reboots never resume an unlock or fabricate door-completion events.
- Unauthorized unlocks flash `BREACH!`, sound 4000 Hz, report status without fabricating door events, and latch an inspection fault. Securing the bay releases the latch once the controller reports healthy and closed (`LOCKER_INSPECTION_AUTO_CLEARED`); a controller that still reports fault or halted cannot clear it. Legitimate unlocks display a 30-second countdown followed by a 2700 Hz reminder every 10 seconds.
- Idle heartbeats report every 15 seconds. **Staff -> Live Lockers** polls every 5 seconds and marks the controller **Offline** after 45 seconds without a valid report.

### Portal Maintenance Controls (Live Lockers)
- **Reset / Unassign Bay:** Releases only an idle packing assignment on a closed bay with fresh feedback. Stock stays reserved so staff can reassign the request. Never unlocks a bay or clears faults.
- **Clear Fault:** Clears the server latch only when the bay reports a fresh locked reading, has no active server session, and the controller explicitly reports neither faulted nor halted.
- **Request Controller Fault Clearance:** Sends a one-time, audited clearance command (valid for 45 seconds, never pulses the relay) on the next non-boot status reporting a closed bay with no active session. Physically inspect and secure the bay first.
- **Open bay:** Fallback when a staff card or the RFID reader cannot be used. Queues a one-time unlock command (15-second TTL, delivered on the next status heartbeat, **5-second pulse**) after validating that the bay reports fresh, closed, healthy and has no active session. The controller runs the same **anytime staff-maintenance cycle** as a staff card tap: no session, no breach, no countdown (the command token is the maintenance access id, recorded as a `STAFF_MAINTENANCE_UNLOCK` audit entry for the requesting staff). The controller acknowledges it; the result is written to the audit log. Also available while a staff card is unusable because the controller is faulted — it requires a healthy, operationally idle bay.
- **Weight check: ON / OFF:** Per-bay advisory switch. The state travels with every status response and the controller applies it on the next heartbeat (`weight::setEnabled`): off stops sampling and clears any latched weight warning. It never affects unlock, fault or breach logic.
- **Calibrate: tare / Calibrate: apply mass:** The two-step portal calibration described in Section 6.5. Commands are staff-only, expire after 15 seconds and are audited as `CONTROLLER_COMMAND_*`.
- **Server session:** the Live Lockers card shows the current server-side access session (`COLLECT · authorized · Ns left`, or `No active session`). `Check server session` on the OLED means the controller saw an active session it does not own — wait for the countdown, or use Reset / Unassign on an idle bay.

### Anytime Staff Maintenance Access (`L01`)
- On a healthy, locked `L01` with no conflicting access cycle, an active, verified staff card can open the bay for supervised maintenance without creating an order session or altering stock.
- If the tapping staff member is already assigned to pack a reserved bay, they receive the normal packing unlock instead.
- **Untimed by design:** a staff-maintenance cycle (card tap or portal **Open bay**) shows `Staff Maintenance` with `Open locker` / `Close door` — there is no 30-second countdown ring, no ajar alarm and no reminder beep. Only load / collect / clearance sessions show the countdown.
- **Offline fallback:** After at least one clean online heartbeat since boot, if Wi-Fi or the server becomes unreachable before sending an RFID scan, cached server `staff_uids` or `MAINTENANCE_STAFF_UIDS` can trigger a single bounded maintenance unlock. The firmware writes a receipt to NVS (8-receipt queue) before pulsing the relay and syncs it to `/api/esp32/status` on reconnect for single-entry auditing.

### Local Staff Fault Clearance (Works Offline)
- With an inspection fault latched, secure the bay closed: a healthy controller releases the latch on its next report, and staff can still force clearance from **Live Lockers** when the controller keeps reporting fault or halted. Unlisted cards are denied locally; tapping while unlocked prompts staff to close the bay first.
- Tapping an authorized staff card while locked starts a 15-second inspection window with one bounded relay pulse. Complete recovery by opening and closing the bay, or by tapping the staff card a second time after the pulse finishes while locked. Letting the 15-second window expire leaves the fault latched.
- On the next clean heartbeat, the controller delivers a `maintenance_clearance_id` receipt to clear the server latch automatically (blocked if an active server session still needs manual reconciliation).

---

## 8. Paired Backup, Restore, and Safe Upgrades

Uploaded schematics live in the `schematic_uploads` Docker volume (`/app/instance/uploads/schematics`) while request metadata and inventory live in PostgreSQL. Always back up and restore both together, and **never run `docker compose down -v`** on a deployment whose data you want to keep (it permanently deletes both named volumes).

### 8.1 Take a Paired Backup (Linux / Raspberry Pi)

Stop the `web` service first so no uploads or database writes occur mid-backup:

```sh
umask 077
set -e
backup="backups/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$backup"
docker compose stop web
docker compose exec -T db sh -ec 'pg_dump --format=custom -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$backup/bank.dump"
docker compose run --rm --no-deps -T web tar -czf - -C /app/instance/uploads/schematics . > "$backup/schematics.tar.gz"
docker compose start web
```

Store `bank.dump` and `schematics.tar.gz` as a matched pair on off-host protected storage and note the deployed Git commit hash.

### 8.2 Restore From a Paired Backup

Test restores in an isolated Compose project with an **empty database and empty schematic volume**, using the same application revision. Keep outbound mail and ESP32 access disabled while verifying:

```sh
set -e
backup="backups/<TIMESTAMP_FOLDER>"
docker compose up -d --wait db
docker compose exec -T db sh -ec 'pg_restore --exit-on-error -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < "$backup/bank.dump"
docker compose run --rm --no-deps -T web tar -xzf - -C /app/instance/uploads/schematics < "$backup/schematics.tar.gz"
docker compose run --rm --no-deps web python -m alembic current
docker compose run --rm --no-deps web python -m alembic heads
```

Confirm `current` matches `heads`, verify uploaded files are readable by the web container user, and test an authorized schematic download before returning to service.

### 8.3 Safe Upgrade Procedure

```sh
# 1. Take a paired backup (Section 8.1) first
# 2. Pull updated code and rebuild
git pull
docker compose build web
# 3. Apply migrations before starting the new web container
docker compose run --rm --no-deps web python -m alembic upgrade head
docker compose run --rm --no-deps web python -m alembic current
# 4. Restart web and verify health
docker compose up -d --wait web
curl -fsS [http://127.0.0.1:5000/health](http://127.0.0.1:5000/health)
```

---

## 9. End-to-End Acceptance and Hardware Commissioning Checklist

### 9.1 Automated Software Verification

Run inside Docker on a disposable stack:

```sh
docker compose run --rm test python -m pytest -v
docker compose run --rm -e RUN_PG_CONCURRENCY_TESTS=true test python -m pytest -v -m postgres tests/integration/postgres
```

### 9.2 End-to-End Functional Walkthrough

Use a disposable database, Mailpit (or controlled test inboxes), a synthetic schematic file, and test RFID cards:

1. Register a student and a lecturer via their registration pages and verify both emails in Mailpit. Sign in as staff and bind an approved staff card in **Accounts & RFID**.
2. With `L01` online, locked, and idle, open the verification email: it must tell the student to stand at `L01` before clicking. Clicking the link signs the student in and lands on the **RFID Card** page, which arms the 60-second registration window by itself. Tap an unbound card and confirm the OLED and portal report success with **zero relay pulse**. Test timeout and duplicate-card rejection with a second account, and confirm re-registration still works later from **Account -> Manage RFID Card**.
3. As the student, add components to the cart, select the lecturer, fill project details, and attach a valid `PDF`, `PNG`, `JPEG`, or `WebP` schematic (up to 10 MiB). Confirm omitting the schematic preserves the cart and blocks submission.
4. As the assigned lecturer, open the request, view/download the schematic, and approve it. Confirm an unrelated account receives `403`/`404` on the schematic URL. On a second request, test rejection and verify reserved stock releases.
5. In **Packing Queue**, assign `L01`. Before loading, test **Reset / Unassign Bay** in Live Lockers and confirm stock stays reserved. Reassign `L01`, tap the assigned staff card, load the parts, and close the bay. Confirm ready status and email trigger only after the full open/close cycle.
6. Tap the student's registered card, collect the parts, and close the bay. Confirm status transitions to `COLLECTED`, stock deducts, borrow-only loans appear (and can be returned by staff), and `L01` becomes available. On an expired test assignment, verify the two-step expired-recovery workflow.
7. Exercise online and offline **Staff Maintenance** access and both **Local** and **Portal** fault clearance. Confirm maintenance never advances an order or changes inventory.

### 9.3 Hardware Bench Commissioning Checklist (Hardware-Pending)

Complete these checks with **12 V lock coil power disconnected first** until all unloaded safety checks pass:

1. Power-cycle and upload repeatedly. Confirm Relay `IN` stays inactive through reset, boot, Wi-Fi outage, and server outage, and verify external inactive bias.
2. Verify OLED wiring, address (`0x3C`), controller setting (`OLED_USE_SSD1306`), and Wi-Fi status header. Calibrate HX711 (Section 6.5).
3. Test the built-in lock switch: locked reports `CLOSED`, unlocked reports `OPEN`. Verify bounce under 250 ms is ignored and stable transitions over 250 ms register reliably.
4. Confirm boot/heartbeat payloads report `L01` from hardware feedback and `L02` to `L04` as `UNKNOWN`, and confirm reboots never generate synthetic door events.
5. Tap an approved `L01` card and verify one bounded pulse (`unlock_ms`); confirm unknown cards, other-locker grants, and API errors never pulse.
6. Confirm `OPEN` sends sequence 1 and `CLOSED` sends sequence 2 with matching session/locker IDs, and confirm a premature `CLOSED` is rejected.
7. Leave `L01` unlocked past 30 seconds: confirm countdown, OLED ajar warning, and 2700 Hz reminder operate while Wi-Fi reconnect and weight monitoring continue. Simulate an unauthorized unlock and confirm `BREACH!`, 4000 Hz tone and the latched inspection fault, then secure the bay and confirm both the tone and the latch clear on the next healthy report.
8. Disconnect Wi-Fi or stop `web` mid-edge, restore connectivity, and verify the NVS retry queue delivers the original event once. Test reboot with a queued edge and reconcile physically.
9. Replay a duplicated RFID scan event ID and verify the server replay response never triggers a second unlock pulse.
10. Verify loading, collection, expired clearance, wrong-locker denial, premature close, weight mismatch/excess, Serial `p`/`c`, and terminal edge rejection (journal halts and retains evidence). Connect 12 V coil power to a loaded bay only after all unloaded checks pass.
11. With coil power disconnected, simulate a breach and verify unlisted cards never pulse the relay. With Wi-Fi off, test staff tap while unlocked, staff tap after locking, 15-second timeout without clearance, and both completion paths. Confirm pulses are bounded and never resume after reset. Reconnect, verify server audit, and test **Request Controller Fault Clearance** confirming zero relay pulse.
12. On a healthy `L01`, compare assigned packing unlock vs. Staff Maintenance unlock (verifying `Staff Maintenance` OLED prompt, 30-second countdown, and unchanged stock/order state). After a clean online heartbeat, disconnect Wi-Fi and test offline maintenance with a cached staff card vs. an unlisted card, then reconnect and confirm single-audit receipt delivery. Verify `L01` weight warnings display in Live Lockers and `L02` to `L04` cannot be selected in Packing Queue.

If server or controller state is ever uncertain, leave the relay de-energized, secure the bay mechanically, record device/event IDs, and reconcile physically before resuming service. Never delete NVS or database rows to bypass an uncertain state.

---

## 10. Troubleshooting Common First-Time Issues

- **Web container exits immediately on startup:** Check `docker compose logs web`. The most common cause is leaving placeholder values for `SECRET_KEY`, `POSTGRES_PASSWORD`, or `ESP32_API_KEY` in `.env`, or enabling both `SMTP_USE_TLS=true` and `SMTP_USE_SSL=true` at the same time.
- **Port `5000` or `8025` already in use:** Stop the conflicting local service, or map a different host port in `docker-compose.override.yml`.
- **Database authentication fails after changing `POSTGRES_PASSWORD`:** PostgreSQL reads `POSTGRES_PASSWORD` only when initializing an empty data volume. On a brand-new disposable test setup, run `docker compose down -v` and re-run migrations and seeding. (Never run `down -v` on a server with real data.)
- **ESP32 fails to connect to Wi-Fi:** Confirm your router/hotspot is broadcasting **2.4 GHz** (not 5 GHz only) and check the SSID/password in `firmware/esp32_locker/config.h`.
- **ESP32 connects to Wi-Fi but shows Server Offline:** Verify `SERVER_BASE_URL` uses your host's real LAN IP (not `localhost` or `127.0.0.1`), `ESP32_API_KEY` and `DEVICE_ID` match `.env` exactly, and Windows Firewall allows inbound TCP `5000` on Private networks.
- **OLED stays blank or garbled:** Check `SDA=22` / `SCL=21` wiring and toggle `OLED_USE_SSD1306` between `0` (SH1106) and `1` (SSD1306), then re-upload.
- **Upload fails with "Access is denied" or "Resource busy" on COM port:** Close Arduino Serial Monitor or any other terminal connected to that port, then retry `arduino-cli upload`.