#!/bin/bash
# kid-control - Script de instalação
# Testado em Linux Mint 22 / Ubuntu 24.04 (base)
# Requer: Python 3, Flask, Timekpr-nExT, Google Chrome, Openbox

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(dirname "$SCRIPT_DIR")"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
info()  { echo -e "${GREEN}[INFO]${NC} $1"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $1"; }
error() { echo -e "${RED}[ERRO]${NC} $1"; exit 1; }

[ "$EUID" -ne 0 ] && error "Execute como root: sudo bash install.sh"

# ── Dependências Python ─────────────────────────────────────────────────────
info "Instalando dependências Python..."
pip3 install flask --quiet

# ── Dashboard (servidor Flask) ───────────────────────────────────────────────
info "Instalando dashboard..."
mkdir -p /opt/kid-dashboard
cp "$ROOT_DIR/src/dashboard/server.py" /opt/kid-dashboard/server.py
chmod 755 /opt/kid-dashboard/server.py

# ── Scripts de sistema ───────────────────────────────────────────────────────
info "Instalando scripts..."
cp "$ROOT_DIR/src/watcher/kid-bonus-watcher.py"   /usr/local/bin/kid-bonus-watcher.py
cp "$ROOT_DIR/src/sync/kid-sync-timekpr.py"       /usr/local/bin/kid-sync-timekpr.py
cp "$ROOT_DIR/src/sync/kid-restore-hours.sh"      /usr/local/bin/kid-restore-hours.sh
cp "$ROOT_DIR/src/launcher/kid-launcher"          /usr/local/bin/kid-launcher
cp "$ROOT_DIR/src/launcher/kid-session-wrapper.sh" /usr/local/bin/kid-session-wrapper.sh
cp "$ROOT_DIR/src/launcher/kid-activity-logger.py" /usr/local/bin/kid-activity-logger.py
chmod 755 /usr/local/bin/kid-*

# ── Diretórios de dados ──────────────────────────────────────────────────────
info "Criando diretórios..."
mkdir -p /var/lib/kid-dashboard/public
mkdir -p /etc/kid-launcher/configs
mkdir -p /etc/kid-launcher/icons
mkdir -p /etc/kid-launcher/photos
mkdir -p /etc/kid-launcher/backgrounds

# ── Config de exemplo ────────────────────────────────────────────────────────
if [ ! -f /var/lib/kid-dashboard/kid-config.json ]; then
    warn "Copiando configuração de exemplo..."
    cp "$ROOT_DIR/config/example/kid-config.example.json" /var/lib/kid-dashboard/kid-config.json
    warn "Edite /var/lib/kid-dashboard/kid-config.json com os usuários reais."
fi

# ── Serviço systemd ──────────────────────────────────────────────────────────
info "Registrando serviço systemd..."
cp "$ROOT_DIR/systemd/kid-dashboard.service" /etc/systemd/system/kid-dashboard.service
systemctl daemon-reload
systemctl enable kid-dashboard
systemctl start kid-dashboard

# ── Cron do watcher ─────────────────────────────────────────────────────────
info "Registrando cron do watcher..."
cp "$ROOT_DIR/cron/kid-bonus-watcher" /etc/cron.d/kid-bonus-watcher
chmod 644 /etc/cron.d/kid-bonus-watcher

# ── Banco de dados inicial ───────────────────────────────────────────────────
info "Inicializando banco de dados..."
python3 -c "
import sqlite3
from pathlib import Path
db = Path('/var/lib/kid-dashboard/credits.db')
with sqlite3.connect(str(db)) as conn:
    conn.executescript('''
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
            user TEXT, amount INTEGER, reason TEXT,
            created_at TEXT DEFAULT (datetime(\"now\",\"localtime\"))
        );
        CREATE TABLE IF NOT EXISTS app_usage (
            user TEXT NOT NULL, app_name TEXT NOT NULL, used_date TEXT NOT NULL,
            PRIMARY KEY (user, app_name, used_date)
        );
    ''')
print('DB OK')
"

echo ""
info "Instalação concluída!"
echo ""
echo "  Painel web:    http://localhost:5000"
echo "  Config:        /var/lib/kid-dashboard/kid-config.json"
echo "  Configs users: /etc/kid-launcher/configs/<user>.json"
echo "  Logs watcher:  journalctl -u kid-dashboard -f"
echo "                 tail -f /var/log/kid-bonus-watcher.log"
echo ""
warn "Próximos passos:"
echo "  1. Crie usuários Linux para cada criança (adduser <nome>)"
echo "  2. Configure /var/lib/kid-dashboard/kid-config.json"
echo "  3. Crie /etc/kid-launcher/configs/<user>.json para cada criança"
echo "  4. Configure o Timekpr-nExT para cada usuário"
echo "  5. Configure o display manager para usar kid-session-wrapper.sh como sessão"
