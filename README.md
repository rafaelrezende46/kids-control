# kid-control

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3.x-000000?logo=flask&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-3-003B57?logo=sqlite&logoColor=white)
![GTK](https://img.shields.io/badge/GTK-3-4A90D9?logo=gnome&logoColor=white)
![Linux](https://img.shields.io/badge/Linux-Mint%2022%20%2F%20Ubuntu%2024-E95420?logo=linux&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-yellow.svg)

Parental control system for Linux, built for home use. Manages screen time, bonuses, apps and blocked sites through a web dashboard — no cloud required, everything runs locally.

<!-- Add screenshot here -->

## Features

- **Web dashboard** — manage all kids from a browser, changes apply immediately
- **Fullscreen launcher** (GTK3) — replaces the desktop; kids only see what you allow
- **Sovereign bonus system** — bonus minutes bypass schedule and daily limits; when exhausted, regular rules kick in automatically
- **Schedule + daily limits** — integrated with Timekpr-nExT for PAM-level session enforcement
- **Weekly app variety limit** — counts distinct days per app per week; blocks when the limit is reached
- **Site blocklist** — edits in the dashboard write `/etc/hosts` and flush the DNS cache instantly
- **Detailed watcher log** — every login, logout, bonus tick and forced logout (with reason) is logged

## Tech Stack

| Layer | Tech |
|---|---|
| Dashboard | Python 3 + Flask |
| Database | SQLite 3 |
| Launcher | Python 3 + GTK3 (PyGObject) |
| Session manager | Openbox + custom wrapper |
| Time enforcement | Timekpr-nExT (PAM) |
| Cron | `/etc/cron.d` (1 min watcher) |
| System service | systemd |

## Getting Started

### Prerequisites

- Linux Mint 22 / Ubuntu 24.04
- Python 3.10+
- `pip3`, `python3-gi` (GTK3 bindings)
- [Timekpr-nExT](https://launchpad.net/timekpr-next) installed
- Google Chrome
- Openbox (`sudo apt install openbox`)

### Install

```bash
git clone https://github.com/realdev-br/kid-control.git
cd kid-control
sudo bash install/install.sh
```

That's it. The script installs dependencies, copies files, registers the systemd service and the cron job, and initialises the SQLite database.

After install:

```
Dashboard → http://localhost:5000
Watcher log → tail -f /var/log/kid-bonus-watcher.log
```

### Configure

1. **Edit the main config** — schedules and daily limits per user:

   ```bash
   sudo nano /var/lib/kid-dashboard/kid-config.json
   ```

   See [`config/example/kid-config.example.json`](config/example/kid-config.example.json) for the format.

2. **Create a launcher config** for each child:

   ```bash
   sudo nano /etc/kid-launcher/configs/<username>.json
   ```

   See [`config/example/user.example.json`](config/example/user.example.json) for the format.

3. **Add the kids as Linux users** (if not already):

   ```bash
   sudo adduser <username>
   ```

4. **Configure Timekpr-nExT** for each user so the PAM enforcement matches your `kid-config.json`. Run `kid-sync-timekpr.py` once to sync automatically:

   ```bash
   sudo /usr/local/bin/kid-sync-timekpr.py
   ```

5. **Set the session** — in your display manager (LightDM/GDM), point the kids' session to `/usr/local/bin/kid-session-wrapper.sh`.

## Project Structure

```
kid-control/
├── install/
│   └── install.sh                  # One-shot installer
├── src/
│   ├── dashboard/
│   │   └── server.py               # Flask dashboard (runs as root via systemd)
│   ├── launcher/
│   │   ├── kid-launcher            # GTK3 fullscreen launcher
│   │   ├── kid-session-wrapper.sh  # Openbox session wrapper (cursor, screensaver)
│   │   └── kid-activity-logger.py  # Logs active window every 30s per user
│   ├── watcher/
│   │   └── kid-bonus-watcher.py    # Cron watcher: consumes bonus/regular, forces logout
│   └── sync/
│       ├── kid-sync-timekpr.py     # Propagates kid-config.json to Timekpr-nExT
│       └── kid-restore-hours.sh    # Restores hours after midnight reset
├── systemd/
│   └── kid-dashboard.service       # systemd unit for the dashboard
├── cron/
│   └── kid-bonus-watcher           # /etc/cron.d drop-in (runs every minute as root)
└── config/
    └── example/
        ├── kid-config.example.json # Schedule and limit config example
        └── user.example.json       # Per-user launcher config example
```

## Configuration Reference

### `kid-config.json`

Main config file at `/var/lib/kid-dashboard/kid-config.json`. Edited via the dashboard or directly.

```json
{
  "victor": {
    "hours": {
      "1": "18;19;20;21",
      "2": "18;19;20;21",
      "6": "10;11;12;13;14;15;16;17;18;19;20;21",
      "7": "10;11;12;13;14;15;16;17;18;19;20;21"
    },
    "daily_limits_seconds": [3600, 3600, 3600, 3600, 3600, 10800, 7200]
  }
}
```

| Field | Description |
|---|---|
| `hours` | Allowed hours per weekday (1=Mon … 7=Sun). Semicolon-separated integers. |
| `daily_limits_seconds` | Daily limit in seconds, one value per weekday (Mon–Sun). |

### Per-user launcher config (`/etc/kid-launcher/configs/<user>.json`)

```json
{
  "display_name": "Victor",
  "greeting_emoji": "🦖",
  "primary_color": "#4A90E2",
  "icon_size": 150,
  "columns": 5,
  "weekly_limit_enabled": true,
  "weekly_limit_days": 3,
  "apps": [
    { "name": "GCompris", "desktop_file": "org.kde.gcompris", "comment": "Jogos educativos" }
  ],
  "shortcuts": [
    {
      "name": "Iguinho",
      "exec": "google-chrome --app=https://www.iguinho.com.br/jogos.html --user-data-dir=/home/victor/.config/chrome-victor",
      "icon": "/etc/kid-launcher/icons/iguinho.png",
      "comment": "Jogos infantis BR"
    }
  ]
}
```

| Field | Description |
|---|---|
| `weekly_limit_enabled` | Enables the weekly app variety limit for this user. |
| `weekly_limit_days` | Max distinct days per week each app can be opened. |
| `apps` | Local apps — resolved via `.desktop` file or `exec` + `icon` path. |
| `shortcuts` | Web shortcuts — opened as Chrome apps in an isolated profile. |

## Bonus System

Bonuses are granted in minutes via the dashboard.

- While `bonus > 0` — the watcher consumes 1 min/tick and **ignores schedule and daily limit**
- When bonus reaches 0 — in the same tick, regular rules are evaluated: if the user is within schedule and has time left, continues normally; otherwise forces logout with a reason logged
- At midnight — bonus expires; daily usage counter resets

## Logs

```bash
# Watcher — bonus, regular, logins, forced logouts with reason
tail -f /var/log/kid-bonus-watcher.log

# Dashboard
journalctl -u kid-dashboard -f

# Timekpr sync
tail -f /var/log/kid-sync-timekpr.log
```

## License

MIT — Built by [RealDev](https://github.com/realdev-br)
