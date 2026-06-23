#!/bin/bash
# kid-control installer
# Tested on Linux Mint 22 / Ubuntu 24.04

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(dirname "$SCRIPT_DIR")"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BOLD='\033[1m'; NC='\033[0m'
ok()   { echo -e "  ${GREEN}✔${NC}  $1"; }
warn() { echo -e "  ${YELLOW}!${NC}  $1"; }
die()  { echo -e "  ${RED}✘${NC}  $1"; exit 1; }
h()    { echo -e "\n${BOLD}$1${NC}"; }

[ "$EUID" -ne 0 ] && die "Run as root: sudo bash install/install.sh"

h "Checking dependencies..."

command -v python3 >/dev/null || die "python3 not found. Install it first."
command -v pip3    >/dev/null || die "pip3 not found. Run: sudo apt install python3-pip"
python3 -c "import gi" 2>/dev/null || die "python3-gi not found. Run: sudo apt install python3-gi gir1.2-gtk-3.0"
command -v openbox >/dev/null || warn "openbox not found. Install: sudo apt install openbox"
command -v timekpra >/dev/null || warn "timekpra not found. Install Timekpr-nExT from https://launchpad.net/timekpr-next"
command -v google-chrome >/dev/null || warn "google-chrome not found — web shortcuts won't work without it."
ok "Dependency check done"

h "Installing Python packages..."
pip3 install flask --quiet
ok "Flask ready"

h "Installing files..."

mkdir -p /opt/kid-dashboard
cp "$ROOT_DIR/src/dashboard/server.py" /opt/kid-dashboard/server.py
chmod 644 /opt/kid-dashboard/server.py
ok "Dashboard → /opt/kid-dashboard/server.py"

install -m 755 "$ROOT_DIR/src/watcher/kid-bonus-watcher.py"   /usr/local/bin/kid-bonus-watcher.py
install -m 755 "$ROOT_DIR/src/sync/kid-sync-timekpr.py"       /usr/local/bin/kid-sync-timekpr.py
install -m 755 "$ROOT_DIR/src/sync/kid-restore-hours.sh"      /usr/local/bin/kid-restore-hours.sh
install -m 755 "$ROOT_DIR/src/launcher/kid-launcher"          /usr/local/bin/kid-launcher
install -m 755 "$ROOT_DIR/src/launcher/kid-session-wrapper.sh" /usr/local/bin/kid-session-wrapper.sh
install -m 755 "$ROOT_DIR/src/launcher/kid-activity-logger.py" /usr/local/bin/kid-activity-logger.py
ok "Scripts → /usr/local/bin/kid-*"

h "Creating data directories..."
mkdir -p /var/lib/kid-dashboard/public
mkdir -p /etc/kid-launcher/{configs,icons,photos,backgrounds}
ok "Directories ready"

h "Initialising database..."
python3 - <<'PYEOF'
import sqlite3
from pathlib import Path
db = Path("/var/lib/kid-dashboard/credits.db")
with sqlite3.connect(str(db)) as conn:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS bonus_pool (
            user TEXT PRIMARY KEY,
            bonus_time INTEGER DEFAULT 0,
            regular_used_today INTEGER DEFAULT 0,
            last_reset_date TEXT DEFAULT '',
            last_updated TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS credits (
            user TEXT PRIMARY KEY,
            balance INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS credit_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user TEXT,
            amount INTEGER,
            reason TEXT,
            created_at TEXT DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS app_usage (
            user TEXT NOT NULL,
            app_name TEXT NOT NULL,
            used_date TEXT NOT NULL,
            PRIMARY KEY (user, app_name, used_date)
        );
    """)
print("  ✔  Database ready → /var/lib/kid-dashboard/credits.db")
PYEOF

h "Registering systemd service..."
cp "$ROOT_DIR/systemd/kid-dashboard.service" /etc/systemd/system/kid-dashboard.service
systemctl daemon-reload
systemctl enable kid-dashboard --quiet
systemctl restart kid-dashboard
ok "kid-dashboard.service enabled and started"

h "Registering cron job..."
cp "$ROOT_DIR/cron/kid-bonus-watcher" /etc/cron.d/kid-bonus-watcher
chmod 644 /etc/cron.d/kid-bonus-watcher
ok "Watcher cron → /etc/cron.d/kid-bonus-watcher (every minute)"

if [ ! -f /var/lib/kid-dashboard/kid-config.json ]; then
    h "Copying example config..."
    cp "$ROOT_DIR/config/example/kid-config.example.json" /var/lib/kid-dashboard/kid-config.json
    warn "No config found — example config copied to /var/lib/kid-dashboard/kid-config.json"
    warn "Edit it to match your users before adding kids to the launcher."
fi

echo ""
echo -e "${GREEN}${BOLD}Installation complete.${NC}"
echo ""
echo "  Dashboard  →  http://localhost:5000"
echo "  Config     →  /var/lib/kid-dashboard/kid-config.json"
echo "  Users      →  /etc/kid-launcher/configs/<username>.json"
echo "  Logs       →  tail -f /var/log/kid-bonus-watcher.log"
echo ""
echo -e "${BOLD}Next steps:${NC}"
echo "  1. Edit kid-config.json with your kids' usernames, schedules and limits"
echo "  2. Create /etc/kid-launcher/configs/<username>.json for each child"
echo "     (see config/example/user.example.json)"
echo "  3. In your display manager, set the kids' session to:"
echo "     /usr/local/bin/kid-session-wrapper.sh"
echo "  4. Run: sudo /usr/local/bin/kid-sync-timekpr.py  (syncs Timekpr-nExT)"
echo ""
