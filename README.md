<a id="english"></a>

# Pi Control Panel

> **Çalışan temel sürüm:** Arayüz ve işlev geliştirmeleri öncesindeki geri dönüş
> noktası `working-baseline-2026-11-05` etiketidir. Kapsam, testler ve canlı Pi ile
> farklar [sürüm notunda](docs/WORKING_BASELINE_2026-11-05.md) açıklanmıştır.

<p align="center">
  <strong>Language:</strong>
  <a href="#english">English (Default)</a> |
  <a href="#turkce">Turkce</a>
</p>

<p align="center">
  <strong>A modern, secure, operations-focused management panel for Raspberry Pi</strong><br/>
  FastAPI + React + Agent + Telemetry + Backup
</p>

<p align="center">
  <img src="https://img.shields.io/badge/platform-Raspberry%20Pi-C51A4A" alt="Platform">
  <img src="https://img.shields.io/badge/backend-FastAPI-009688" alt="Backend">
  <img src="https://img.shields.io/badge/frontend-React%20%2B%20Vite-4F46E5" alt="Frontend">
  <img src="https://img.shields.io/badge/security-Tailscale%20First-0A66C2" alt="Security">
  <img src="https://img.shields.io/badge/license-MIT-2563EB" alt="License">
</p>

---

## Overview

Pi Control Panel is a production-ready web platform that lets you monitor and manage Raspberry Pi devices from a single interface.

- Real-time system telemetry (CPU, RAM, disk, temperature, load, RX/TX)
- Internet reachability, observed Pi running state and measured PMIC power rails ([measurement limits](docs/HOST_TELEMETRY.md))
- systemd service management and core operational commands
- USB/Serial/IoT device discovery and control
- Browser-based terminal (with security layers)
- Alert rules, audit logs, archiving, and backups
- Local daily export and retention archiving flow

> Security model: Tailscale-first by default and not directly exposed to the public internet.

AdGuard Home integration has been removed from the panel. Updating the source does
not uninstall independently installed services or change the Pi's DNS settings.
Future NAS support and third-party app store integration are tracked in [TODO.md](TODO.md).

---

## Screenshots

<p align="center">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.25.48.png" alt="Screenshot 01" width="48%">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.25.55.png" alt="Screenshot 02" width="48%">
</p>
<p align="center">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.26.04.png" alt="Screenshot 03" width="48%">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.26.09.png" alt="Screenshot 04" width="48%">
</p>
<p align="center">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.26.19.png" alt="Screenshot 05" width="48%">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.28.05.png" alt="Screenshot 06" width="48%">
</p>
<p align="center">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.28.10.png" alt="Screenshot 07" width="48%">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.28.21.png" alt="Screenshot 08" width="48%">
</p>
<p align="center">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.28.25.png" alt="Screenshot 09" width="48%">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.28.48.png" alt="Screenshot 10" width="48%">
</p>

---

## Tech Stack

| Layer | Technologies |
|---|---|
| UI | React 18, Vite 5, Tailwind CSS, Recharts, Radix UI, XTerm |
| API | FastAPI, Uvicorn, Pydantic v2, aiosqlite, slowapi, SSE |
| Agent | Python-based system agent, Unix socket RPC, psutil, docker, MQTT |
| Data | SQLite (`control.db`, `telemetry.db`) |
| Reverse Proxy | Caddy |
| Testing & Quality | Vitest, Testing Library, Pytest, Ruff, Black, MyPy, ESLint |
| Infrastructure | systemd services, Tailscale access, script-based deployment |

---

## Architecture

```mermaid
flowchart TD
    A[Client Browser] --> B[Caddy :80]
    B --> C[FastAPI API :8080]
    C --> D[(control.db)]
    C --> E[(telemetry.db)]
    C --> F[Pi Agent via Unix Socket]
    C --> G[SSE Stream]
    F --> H[System / Devices / Docker / MQTT]
```

Core flow:

1. UI is served through Caddy.
2. `/api/*` requests are proxied to FastAPI.
3. API handles DB, background jobs, agent RPC, and SSE streams.
4. Agent collects host-level system/device data and executes commands.

---

[Rust ve performans değerlendirmesi (Türkçe)](docs/RUST_VE_IYILESTIRME.md)

## Project Structure

```text
.
|-- panel/
|   |-- ui/                    # React + Vite frontend
|   `-- api/                   # FastAPI backend
|-- agent/                     # Pi agent (RPC, telemetry, providers)
|-- esp/                       # ESP32 example firmware files
|-- scripts/                   # Install, update, and verification scripts
|-- caddy/                     # Caddy config
|-- docs/                      # API, security, and operations docs
|-- install.sh                 # Native install on Pi
`-- deploy-native.sh           # One-command remote deploy
```

---

## Installation

### 1) Remote Deployment (Mac/Linux -> Pi)

```bash
git clone https://github.com/BGirginn/rasp_pi_webUI.git
cd rasp_pi_webUI
./deploy-native.sh pi@<tailscale-ip-or-lan-ip>
```

In this flow, the script:

- Tests SSH connection
- Syncs project files to target via rsync
- Runs `install.sh` on target
- Performs API health check

### 2) Direct Installation on Pi

```bash
git clone https://github.com/BGirginn/rasp_pi_webUI.git
cd rasp_pi_webUI
chmod +x install.sh
sudo ./install.sh
```

Common options:

```bash
sudo ./install.sh --skip-preflight
sudo ./install.sh --no-tailscale
sudo ./install.sh --upgrade
```

After installation:

- UI: `http://<pi-ip>`
- API health: `http://<pi-ip>/api/health`
- API docs (if debug enabled): `http://<pi-ip>/api/docs`

---

## Local Development

For the synchronized local/Pi workflow and portable test setup, see
[Source synchronization](docs/SOURCE_SYNC.md).

### API (FastAPI)

```bash
cd panel/api
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8080 --reload
```

### UI (React + Vite)

```bash
cd panel/ui
npm install
npm run dev -- --host 0.0.0.0 --port 5173
```

### Tests

```bash
# API
cd panel/api && pytest

# UI
cd panel/ui && npm test
```

---

## Configuration

Example env file: [`.env.example`](./.env.example)

Common variables:

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_PATH` | `/var/lib/pi-control/control.db` | Main app database |
| `TELEMETRY_DB_PATH` | `/var/lib/pi-control/telemetry.db` | Telemetry database |
| `AGENT_SOCKET` | `/run/pi-agent/agent.sock` | API-Agent RPC socket path |
| `JWT_SECRET_FILE` | `/etc/pi-control/jwt_secret` | JWT secret file |
| `API_DEBUG` | `false` | Enables debug and docs |
| `PANEL_ALLOW_LAN` | `false` | LAN access mode |
| `BACKUP_DAILY_EXPORT_HOUR` | `0` | Daily export hour |
| `BACKUP_DAILY_EXPORT_MINUTE` | `5` | Daily export minute |

Default admin at first startup:

- username: `admin`
- password: `admin123`

Override default password during install:

```bash
sudo DEFAULT_ADMIN_PASSWORD='a-strong-password' ./install.sh
```

---

## Operations and Maintenance

```bash
# Service status
sudo systemctl status pi-control
sudo systemctl status pi-agent
sudo systemctl status caddy

# Logs
sudo journalctl -u pi-control -f
sudo journalctl -u pi-agent -f
sudo journalctl -u caddy -f

# Service restart
sudo systemctl restart pi-control
sudo systemctl restart pi-agent
sudo systemctl restart caddy

# Update flow
sudo ./scripts/update.sh
```

Note: Google Drive backup integration is temporarily disabled.

---

## Latest Update Notes

**Current date:** 2026-03-27

- Improved metric selection/filter flow in telemetry history.
- Added stabilizations to reduce unnecessary UI resets during live metric refresh.
- Refined category-based styling in Devices and strengthened dedupe behavior for repeated records.
- Improved resilience in API background service startup and logging flows.
- Simplified and accelerated install/update scripts for operational usage.
- Google Drive backup system is temporarily removed (local backup remains active).

---

## TODO

- [ ] Re-enable Google Drive backup integration with a new flow.

---

## Troubleshooting

```bash
# Is API up?
curl -s http://127.0.0.1:8080/api/health

# Last 100 logs
sudo journalctl -u pi-control -n 100 --no-pager

# Validate Caddy config
sudo caddy validate --config /etc/caddy/Caddyfile
```

If dashboard is not accessible:

1. Check connection with `tailscale status`.
2. Verify services with `sudo systemctl status pi-control caddy`.
3. Test `http://<pi-ip>/api/health`.

---

## License

MIT License - see [LICENSE](./LICENSE) for details.

<a id="turkce"></a>

# Pi Control Panel (Turkce)

<p align="center">
  <strong>Dil:</strong>
  <a href="#english">English (Varsayilan)</a> |
  <a href="#turkce">Turkce</a>
</p>

<p align="center">
  <strong>Raspberry Pi icin modern, guvenli ve operasyon odakli yonetim paneli</strong><br/>
  FastAPI + React + Agent + Telemetry + Backup
</p>

<p align="center">
  <img src="https://img.shields.io/badge/platform-Raspberry%20Pi-C51A4A" alt="Platform">
  <img src="https://img.shields.io/badge/backend-FastAPI-009688" alt="Backend">
  <img src="https://img.shields.io/badge/frontend-React%20%2B%20Vite-4F46E5" alt="Frontend">
  <img src="https://img.shields.io/badge/security-Tailscale%20First-0A66C2" alt="Security">
  <img src="https://img.shields.io/badge/license-MIT-2563EB" alt="License">
</p>

---

## Genel Bakis

Pi Control Panel, Raspberry Pi cihazlarini tek noktadan izlemenizi ve yonetmenizi saglayan production-ready bir web platformudur.

- Gercek zamanli sistem telemetrisi (CPU, RAM, disk, sicaklik, load, RX/TX)
- systemd servis yonetimi ve temel operasyon komutlari
- USB/Serial/IoT cihaz kesfi ve kontrolu
- Tarayici uzerinden terminal (guvenlik katmanlariyla)
- Alarm kurallari, audit izleri, arsiv ve yedekleme
- Lokal gunluk export ve retention arsivleme akisi

> Guvenlik modeli: varsayilan olarak Tailscale-first ve internete dogrudan acik degil.

AdGuard Home entegrasyonu panelden kaldırıldı. Kaynak güncellemesi bağımsız kurulmuş
servisleri kaldırmaz veya Pi'nin DNS ayarlarını değiştirmez. Gelecekteki NAS düzenlemesi
ve üçüncü taraf app store entegrasyonu [TODO.md](TODO.md) içinde takip edilir.

---

## Ekran Goruntuleri

<p align="center">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.25.48.png" alt="Screenshot 01" width="48%">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.25.55.png" alt="Screenshot 02" width="48%">
</p>
<p align="center">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.26.04.png" alt="Screenshot 03" width="48%">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.26.09.png" alt="Screenshot 04" width="48%">
</p>
<p align="center">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.26.19.png" alt="Screenshot 05" width="48%">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.28.05.png" alt="Screenshot 06" width="48%">
</p>
<p align="center">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.28.10.png" alt="Screenshot 07" width="48%">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.28.21.png" alt="Screenshot 08" width="48%">
</p>
<p align="center">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.28.25.png" alt="Screenshot 09" width="48%">
  <img src="./ReadMePhotos/Screenshot%202026-03-27%20at%2014.28.48.png" alt="Screenshot 10" width="48%">
</p>

---

## Teknoloji Yigini

| Katman | Teknolojiler |
|---|---|
| UI | React 18, Vite 5, Tailwind CSS, Recharts, Radix UI, XTerm |
| API | FastAPI, Uvicorn, Pydantic v2, aiosqlite, slowapi, SSE |
| Agent | Python tabanli sistem agenti, Unix socket RPC, psutil, docker, MQTT |
| Veri | SQLite (`control.db`, `telemetry.db`) |
| Reverse Proxy | Caddy |
| Test ve Kalite | Vitest, Testing Library, Pytest, Ruff, Black, MyPy, ESLint |
| Altyapi | systemd servisleri, Tailscale erisimi, script tabanli deployment |

---

## Mimari

```mermaid
flowchart TD
    A[Client Browser] --> B[Caddy :80]
    B --> C[FastAPI API :8080]
    C --> D[(control.db)]
    C --> E[(telemetry.db)]
    C --> F[Pi Agent via Unix Socket]
    C --> G[SSE Stream]
    F --> H[System / Devices / Docker / MQTT]
```

Temel calisma modeli:

1. UI, Caddy uzerinden servis edilir.
2. `/api/*` istekleri FastAPI'ye proxylenir.
3. API; DB, background joblar, agent RPC ve SSE akislarini yonetir.
4. Agent, host seviyesinde cihaz/servis/sistem bilgilerini toplar ve komut uygular.

---

## Proje Yapisi

```text
.
|-- panel/
|   |-- ui/                    # React + Vite frontend
|   `-- api/                   # FastAPI backend
|-- agent/                     # Pi agent (RPC, telemetry, providers)
|-- esp/                       # ESP32 ornek firmware dosyalari
|-- scripts/                   # Kurulum, guncelleme, dogrulama scriptleri
|-- caddy/                     # Caddy config
|-- docs/                      # API, guvenlik ve operasyon dokumanlari
|-- install.sh                 # Pi uzerinde native kurulum
`-- deploy-native.sh           # Uzak hosta tek komut deploy
```

---

## Kurulum

### 1) Uzak Deployment (Mac/Linux -> Pi)

```bash
git clone https://github.com/BGirginn/rasp_pi_webUI.git
cd rasp_pi_webUI
./deploy-native.sh pi@<tailscale-ip-veya-lan-ip>
```

Bu akista script:

- SSH baglantisini test eder
- proje dosyalarini rsync ile hedefe tasir
- hedefte `install.sh` calistirir
- API health kontrolu yapar

### 2) Pi Uzerinde Dogrudan Kurulum

```bash
git clone https://github.com/BGirginn/rasp_pi_webUI.git
cd rasp_pi_webUI
chmod +x install.sh
sudo ./install.sh
```

Sik kullanilan opsiyonlar:

```bash
sudo ./install.sh --skip-preflight
sudo ./install.sh --no-tailscale
sudo ./install.sh --upgrade
```

Kurulum sonrasi:

- UI: `http://<pi-ip>`
- API health: `http://<pi-ip>/api/health`
- API docs (debug aciksa): `http://<pi-ip>/api/docs`

---

## Yerel Gelistirme

### API (FastAPI)

```bash
cd panel/api
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8080 --reload
```

### UI (React + Vite)

```bash
cd panel/ui
npm install
npm run dev -- --host 0.0.0.0 --port 5173
```

### Testler

```bash
# API
cd panel/api && pytest

# UI
cd panel/ui && npm test
```

---

## Konfigurasyon

Ornek env dosyasi: [`.env.example`](./.env.example)

Sik kullanilan degiskenler:

| Degisken | Varsayilan | Amac |
|---|---|---|
| `DATABASE_PATH` | `/var/lib/pi-control/control.db` | Ana uygulama veritabani |
| `TELEMETRY_DB_PATH` | `/var/lib/pi-control/telemetry.db` | Telemetry veritabani |
| `AGENT_SOCKET` | `/run/pi-agent/agent.sock` | API-Agent RPC socket yolu |
| `JWT_SECRET_FILE` | `/etc/pi-control/jwt_secret` | JWT secret dosyasi |
| `API_DEBUG` | `false` | Debug ve docs aktivasyonu |
| `PANEL_ALLOW_LAN` | `false` | LAN erisim modu |
| `BACKUP_DAILY_EXPORT_HOUR` | `0` | Gunluk export saati |
| `BACKUP_DAILY_EXPORT_MINUTE` | `5` | Gunluk export dakikasi |

Ilk acilista varsayilan admin:

- kullanici: `admin`
- sifre: `admin123`

Kurulumda sifre override:

```bash
sudo DEFAULT_ADMIN_PASSWORD='guclu-bir-sifre' ./install.sh
```

---

## Operasyon ve Bakim

```bash
# Servis durumlari
sudo systemctl status pi-control
sudo systemctl status pi-agent
sudo systemctl status caddy

# Loglar
sudo journalctl -u pi-control -f
sudo journalctl -u pi-agent -f
sudo journalctl -u caddy -f

# Servis restart
sudo systemctl restart pi-control
sudo systemctl restart pi-agent
sudo systemctl restart caddy

# Guncelleme akisi
sudo ./scripts/update.sh
```

Not: Google Drive backup entegrasyonu gecici olarak devre disidir.

---

## Son Guncelleme Notlari

**Guncel tarih:** 2026-03-27

- Telemetry history ekraninda metrik bazli secim/filtre akisi iyilestirildi.
- Canli metrik yenilemelerinde gereksiz UI resetlerini azaltan stabilizasyonlar eklendi.
- Devices ekraninda kategori tabanli stil yapisi netlestirildi ve tekrar eden kayitlara karsi dedupe mantigi guclendirildi.
- API tarafinda background servis baslatma ve loglama akislarinda dayaniklilik artirildi.
- Kurulum/guncelleme scriptleri operasyonel kullanim icin sadelestirildi ve hizlandirildi.
- Google Drive backup sistemi gecici olarak kaldirildi (local backup aktif).

---

## TODO

- [ ] Google Drive backup entegrasyonunu yeni akisla tekrar devreye almak.

---

## Sorun Giderme

```bash
# API ayakta mi?
curl -s http://127.0.0.1:8080/api/health

# Son 100 log
sudo journalctl -u pi-control -n 100 --no-pager

# Caddy config dogrulama
sudo caddy validate --config /etc/caddy/Caddyfile
```

Dashboard acilmiyorsa:

1. `tailscale status` ile baglantiyi kontrol edin.
2. `sudo systemctl status pi-control caddy` ile servis durumlarini dogrulayin.
3. `http://<pi-ip>/api/health` yanitini test edin.

---

## Lisans

MIT License - detaylar icin [LICENSE](./LICENSE).

Günlük servis/dosya yönetimi geliştirmeleri ve doğrulama sınırları: [2026-11-05 uygulama notu](docs/OPERATIONS_WORKSPACE_2026-11-05.md).

### Storage and Git workspaces

Open **Files → This Pi** to browse accessible partitions, user folders, and registered project folders. Devices lists the system disk and partitions. Use **Open in Files** on a mounted external partition, or **Mount** on a supported removable USB partition. External volumes are browsable under `/mnt`, `/media`, or `/run/media` when the panel service account can access their contents. The native installer mounts on behalf of that account. Linux filesystem ownership still applies.

In **Devices → Storage**, expand **Partition details** to see device paths and UUIDs. Admins can format or relabel a writable, unmounted USB partition. **Format partition** erases the selected partition's files and preserves the partition table. **Format disk** erases the whole USB disk. Both formats require typing the named target and run through **Jobs**.

In **Projects**, register an existing folder, then open or initialize its repository. To clone, register an empty folder and enter the repository URL. Admins generate a dedicated SSH key and verify the server's fingerprint in **Git SSH settings**. Add the displayed public key to your Git server with the access the Pi needs. Pull applies fast-forward updates. The workbench supports standalone Git working trees and a single `origin`. Git linked worktrees and submodules are outside this workbench's scope.

### Temporary Pi desktop login

On the Pi, open **Pi Control Panel** from the desktop's System menu. The native installer enables this shortcut for the Linux account running `pi-control.service`. The launcher must run in that account's active local X11 or Wayland logind session. It opens the panel directly at `http://127.0.0.1:8080/` and signs in as the existing panel user `admin`. A missing desktop session, a disabled shortcut, or an expired ticket leaves the ordinary sign-in screen available.

The API issues a single-use, 30-second ticket over `/run/pi-control/desktop-login.sock` (mode 0600), verifies the caller's Linux credentials and graphical session, and records successful exchanges as `desktop_login` in the audit log. Remote URLs still require the configured credentials. An established desktop session follows the usual refresh and logout rules, and privileged actions retain their step-up checks.

To switch off new desktop logins, run `sudo systemctl edit pi-control.service` and add the following override, then run `sudo systemctl restart pi-control.service`. Existing sessions can be revoked from the panel.

```ini
[Service]
Environment=PI_DESKTOP_LOGIN=0
```
