#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Painel Web v3 - gerenciamento completo do PC das criancas."""

import os, sys, json, sqlite3, subprocess, re, shutil
from pathlib import Path
from datetime import datetime, date
from functools import wraps

try:
    from flask import Flask, render_template_string, request, redirect, url_for, session, send_file
except ImportError:
    print("ERRO: Flask nao instalado.")
    sys.exit(1)

CHILDREN = ["victor", "lavinia", "nathally"]
DISPLAY_NAMES = {"victor": "Victor", "lavinia": "Lavinia", "nathally": "Nathally"}
COLORS = {"victor": "#4A90E2", "lavinia": "#E91E63", "nathally": "#7B1FA2"}

CONFIG_FILE = Path("/etc/kid-dashboard/config.json")
DB_FILE = Path("/var/lib/kid-dashboard/credits.db")
REPORTS_DIR = Path("/home/rafael/relatorios")
KID_LAUNCHER_CONFIGS = Path("/etc/kid-launcher/configs")
KID_LAUNCHER_PHOTOS = Path("/etc/kid-launcher/photos")
HOSTS_BLOCKLIST = Path("/home/rafael/setup/04-blocking/hosts-blocklist.txt")
APPS_DIR = Path("/usr/share/applications")

DEFAULT_CFG = {"username": "rafael", "password_hash": "", "secret_key": os.urandom(24).hex(), "port": 5000, "host": "0.0.0.0"}

def load_cfg():
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE) as f:
            return json.load(f)
    return DEFAULT_CFG.copy()

CFG = load_cfg()
app = Flask(__name__)
app.secret_key = CFG.get("secret_key", "change-me")
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10MB upload max


# ============================================================
# Helpers - DB
# ============================================================
def db():
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_FILE))
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS credits (
            user TEXT PRIMARY KEY,
            balance_minutes INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS credit_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user TEXT NOT NULL,
            delta_minutes INTEGER NOT NULL,
            reason TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        );
        CREATE TABLE IF NOT EXISTS app_usage (
            user TEXT NOT NULL,
            app_name TEXT NOT NULL,
            used_date TEXT NOT NULL,
            PRIMARY KEY (user, app_name, used_date)
        );""")
        for kid in CHILDREN:
            conn.execute("INSERT OR IGNORE INTO credits(user, balance_minutes) VALUES(?, 0)", (kid,))


def get_credits(user):
    """Retorna o saldo atual de bonus_time (que zera diariamente)."""
    with db() as conn:
        row = conn.execute("SELECT bonus_time FROM bonus_pool WHERE user=?", (user,)).fetchone()
        return row["bonus_time"] if row else 0


def add_credits(user, minutes, reason=""):
    with db() as conn:
        conn.execute("UPDATE credits SET balance_minutes = balance_minutes + ? WHERE user=?", (minutes, user))
        conn.execute("INSERT INTO credit_transactions(user, delta_minutes, reason) VALUES(?, ?, ?)", (user, minutes, reason))


def get_credit_history(user, limit=50):
    """So transacoes de hoje."""
    today_str = date.today().isoformat()
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM credit_transactions WHERE user=? AND date(created_at) = ? ORDER BY created_at DESC LIMIT ?",
            (user, today_str, limit)).fetchall()
        return [dict(r) for r in rows]


# ============================================================
# Helpers - Auth
# ============================================================
def login_required(f):
    @wraps(f)
    def w(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return w


# ============================================================
# Helpers - Sistema
# ============================================================
def get_logged_in_users():
    try:
        r = subprocess.run(["who"], capture_output=True, text=True, timeout=2)
        users = set()
        for line in r.stdout.strip().split("\n"):
            parts = line.split()
            if len(parts) >= 2 and parts[0] in CHILDREN:
                users.add(parts[0])
        return sorted(users)
    except Exception:
        return []


def get_today_usage_minutes(user):
    """Minutos USADOS hoje. Le state file (fonte real) ou cai pra TIME_SPENT_DAY do timekpra."""
    try:
        sf = Path("/var/lib/kid-dashboard/public/state-" + user + ".json")
        if sf.exists():
            data = json.loads(sf.read_text())
            limit = get_today_limit_minutes(user)
            remaining = data.get("minutes_remaining", limit)
            return max(0, limit - remaining)
    except Exception:
        pass
    try:
        r = subprocess.run(["timekpra", "--userinfo", user], capture_output=True, text=True, timeout=3)
        for line in r.stdout.split("\n"):
            if "TIME_SPENT_DAY" in line:
                m = re.search(r"(\d+)", line)
                if m:
                    return int(m.group(1)) // 60
    except Exception:
        pass
    return 0


def get_today_limit_minutes(user):
    """Limite em minutos do dia atual - lido do kid-config.json."""
    try:
        cfg_path = Path("/var/lib/kid-dashboard/kid-config.json")
        if cfg_path.exists():
            data = json.loads(cfg_path.read_text())
            user_cfg = data.get(user, {})
            ds = user_cfg.get("daily_limits_seconds", [3600]*7)
            today = date.today().weekday()
            if today < len(ds):
                return int(ds[today]) // 60
    except Exception:
        pass
    return 60


def get_user_limits(user):
    limits = {"daily_minutes": [60]*7, "weekly_minutes": 600,
              "hours_start": 14, "hours_start_min": 0,
              "hours_end": 19, "hours_end_min": 0}
    try:
        cfg_path = Path("/var/lib/kid-dashboard/kid-config.json")
        if cfg_path.exists():
            data = json.loads(cfg_path.read_text())
            user_cfg = data.get(user, {})
            ds = user_cfg.get("daily_limits_seconds", [3600]*7)
            limits["daily_minutes"] = [s // 60 for s in ds[:7]]
            wl = user_cfg.get("weekly_limit_seconds", 36000)
            limits["weekly_minutes"] = wl // 60
            hours = user_cfg.get("hours", {})
            day1 = hours.get("1", "")
            if day1:
                sh, sm, eh, em = timekpr_to_time_range(day1)
                limits["hours_start"] = sh
                limits["hours_start_min"] = sm
                limits["hours_end"] = eh
                limits["hours_end_min"] = em
    except Exception:
        pass
    return limits


def set_user_limits(user, daily, weekly, hs, sm, he, em):
    """Salva config em kid-config.json. Nao mexe no Timekpr (passivo)."""
    errs = []
    try:
        cfg_path = Path("/var/lib/kid-dashboard/kid-config.json")
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        if cfg_path.exists():
            try: data = json.loads(cfg_path.read_text())
            except: pass
        if user not in data:
            data[user] = {}
        data[user]["daily_limits_seconds"] = [m * 60 for m in daily]
        data[user]["weekly_limit_seconds"] = weekly * 60
        hours_str = time_range_to_timekpr(hs, sm, he, em)
        if not hours_str:
            hours_str = ";".join(str(h) for h in range(hs, he))
        data[user]["hours"] = {str(d): hours_str for d in range(1, 8)}
        cfg_path.write_text(json.dumps(data, indent=2))
    except Exception as e:
        errs.append("Salvar config: " + str(e))
    return errs


def parse_desktop(path):
    data = {}
    in_main = False
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line == "[Desktop Entry]":
                    in_main = True; continue
                if line.startswith("[") and in_main: break
                if in_main and "=" in line:
                    k, v = line.split("=", 1)
                    data[k] = v
    except Exception:
        return None
    return data


def list_all_apps():
    """Lista todos os apps instalados com Categories Game/Education."""
    apps = []
    seen = set()
    for f in APPS_DIR.iterdir():
        if not f.name.endswith(".desktop"): continue
        did = f.name[:-8]
        if did in seen: continue
        seen.add(did)
        d = parse_desktop(f)
        if not d or d.get("NoDisplay","").lower()=="true" or d.get("Hidden","").lower()=="true":
            continue
        if d.get("Type", "Application") != "Application": continue
        cats = d.get("Categories", "")
        apps.append({"id": did, "name": d.get("Name", did), "cats": cats, "comment": d.get("Comment", "")})
    return sorted(apps, key=lambda a: a["name"].lower())


def load_kid_config(kid):
    p = KID_LAUNCHER_CONFIGS / f"{kid}.json"
    with open(p) as f:
        return json.load(f)


def save_kid_config(kid, cfg):
    p = KID_LAUNCHER_CONFIGS / f"{kid}.json"
    with open(p, "w") as f:
        json.dump(cfg, f, indent=4, ensure_ascii=False)


def read_blocklist():
    if not HOSTS_BLOCKLIST.exists(): return []
    lines = []
    with open(HOSTS_BLOCKLIST) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                lines.append(line)
    return sorted(set(lines))


def write_blocklist(domains):
    HOSTS_BLOCKLIST.parent.mkdir(parents=True, exist_ok=True)
    with open(HOSTS_BLOCKLIST, "w") as f:
        f.write("# Lista de dominios bloqueados gerenciada pelo painel\n")
        f.write("# Edite via http://<ip>:5000/blocklist\n\n")
        for d in sorted(set(domains)):
            f.write(d + "\n")


def apply_blocklist():
    """Aplica a blocklist em /etc/hosts."""
    domains = read_blocklist()
    HOSTS = Path("/etc/hosts")
    backup = Path(f"/etc/hosts.backup.{datetime.now():%Y%m%d-%H%M%S}")
    shutil.copy(HOSTS, backup)
    content = HOSTS.read_text()
    # Remove bloco antigo
    content = re.sub(
        r"# === KID-PC BLOCKLIST START ===.*?# === KID-PC BLOCKLIST END ===\n?",
        "", content, flags=re.DOTALL)
    block = "# === KID-PC BLOCKLIST START ===\n"
    for d in domains:
        block += f"127.0.0.1 {d}\n"
    block += "# === KID-PC BLOCKLIST END ===\n"
    HOSTS.write_text(content.rstrip() + "\n\n" + block)
    # Flush DNS para aplicar imediatamente
    for _c in [["systemd-resolve","--flush-caches"],["resolvectl","flush-caches"]]:
        try: import subprocess as _sp; _sp.run(_c, timeout=3, capture_output=True)
        except Exception: pass
    return len(domains)


def system_info():
    info = {}
    try:
        info["hostname"] = subprocess.check_output(["hostname"], text=True).strip()
        info["ip"] = subprocess.check_output(["hostname", "-I"], text=True).strip().split()[0]
        info["uptime"] = subprocess.check_output(["uptime", "-p"], text=True).strip()
        info["disk"] = subprocess.check_output(["df", "-h", "/"], text=True).strip().split("\n")[1]
        info["memory"] = subprocess.check_output(["free", "-h"], text=True).strip().split("\n")[1]
        info["kernel"] = subprocess.check_output(["uname", "-r"], text=True).strip()
    except Exception as e:
        info["error"] = str(e)
    return info


# ============================================================
# Templates (compactos)
# ============================================================
BASE_CSS = """
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body { font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; background: #f0f4f8; margin: 0; }

header { background: #4A90E2; color: white; padding: 12px 16px;
         display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; }
header h1 { margin: 0; font-size: 18px; flex: 1 1 auto; min-width: 0; }
nav { display: flex; gap: 6px; flex-wrap: wrap; }
nav a { color: white; text-decoration: none; padding: 8px 12px;
        border: 1px solid rgba(255,255,255,0.4); border-radius: 6px;
        font-size: 13px; min-height: 36px; display: inline-flex; align-items: center; }
nav a:hover, nav a.active { background: rgba(255,255,255,0.2); }

.container { max-width: 1200px; margin: 16px auto; padding: 0 12px; }

.card { background: white; border-radius: 10px; box-shadow: 0 2px 8px rgba(0,0,0,0.06);
        margin-bottom: 16px; overflow: hidden; }
.card-header { padding: 12px 16px; color: white; }
.card-header h2 { margin: 0; font-size: 17px; }
.card-body { padding: 16px; }

.btn { padding: 10px 14px; border: none; border-radius: 6px; cursor: pointer;
       font-size: 14px; text-decoration: none; display: inline-block;
       min-height: 42px; line-height: 1.2; touch-action: manipulation; }
.btn:hover, .btn:active { opacity: 0.9; }
.btn-pri { background: #4CAF50; color: white; }
.btn-warn { background: #FF9800; color: white; }
.btn-danger { background: #F44336; color: white; }
.btn-info { background: #2196F3; color: white; }
.btn-edit { background: #FF9800; color: white; }
.btn-save { padding: 12px 24px; background: #4CAF50; color: white; border: none;
            border-radius: 8px; font-size: 14px; cursor: pointer; font-weight: bold; min-height: 44px; }

input, textarea, select { padding: 10px; border: 2px solid #ddd; border-radius: 6px;
                          font-size: 16px; font-family: inherit; }
input[type=text], input[type=url], input[type=password], textarea, select { width: 100%; }
input[type=number] { width: 100%; max-width: 120px; }
input[type=color] { min-height: 44px; padding: 4px; cursor: pointer; width: 60px; }
input[type=file] { width: 100%; }

table { width: 100%; border-collapse: collapse; }
table th, table td { padding: 10px 12px; text-align: left; border-bottom: 1px solid #eee; font-size: 14px; vertical-align: middle; }
table th { background: #f5f5f5; font-weight: bold; }
.card-body table { display: block; overflow-x: auto; -webkit-overflow-scrolling: touch; }

.success { background: #d4edda; padding: 12px; border-radius: 6px; color: #155724; margin-bottom: 16px; }
.error { background: #f8d7da; padding: 12px; border-radius: 6px; color: #721c24; margin-bottom: 16px; }
.notice { background: #fff3cd; padding: 12px; border-radius: 6px; color: #856404; margin-bottom: 16px; font-size: 14px; }

.row { display: flex; gap: 10px; margin-bottom: 10px; align-items: center; flex-wrap: wrap; }
.row label { min-width: 120px; font-size: 14px; color: #555; }

.actions { padding: 12px 16px; background: #f9f9f9; display: flex; gap: 8px; flex-wrap: wrap; }
.actions .btn, .actions a, .actions button { flex: 0 0 auto; }
.actions form { display: inline; }

.online { background: #4CAF50; color: white; padding: 2px 8px; border-radius: 12px; font-size: 11px; font-weight: bold; vertical-align: middle; }
.offline { background: #999; color: white; padding: 2px 8px; border-radius: 12px; font-size: 11px; vertical-align: middle; }

.bar { background: #eee; height: 12px; border-radius: 6px; overflow: hidden; margin: 6px 0; }
.bar-fill { height: 100%; background: #4CAF50; transition: width 0.3s; }
.bar-fill.warn { background: #FF9800; }
.bar-fill.danger { background: #F44336; }

.cards { display: grid; grid-template-columns: 1fr; gap: 12px; }

img { max-width: 100%; height: auto; }

/* === DESKTOP/TABLET === */
@media (min-width: 600px) {
    .cards { grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; }
    .container { padding: 0 16px; margin: 20px auto; }
    header h1 { font-size: 20px; }
    .card-header h2 { font-size: 18px; }
}
@media (min-width: 900px) {
    .cards { grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 20px; }
}

/* === MOBILE (menos de 600px) === */
@media (max-width: 599px) {
    header { padding: 10px 12px; }
    header h1 { font-size: 16px; }
    nav { width: 100%; justify-content: flex-start; gap: 4px; }
    nav a { padding: 8px 10px; font-size: 12px; flex: 1 1 calc(33% - 4px); text-align: center; min-height: 38px; justify-content: center; }
    .row { flex-direction: column; align-items: stretch; }
    .row label { min-width: 100%; margin-bottom: 4px; font-weight: bold; }
    .row input { max-width: 100%; }
    .actions { flex-direction: column; gap: 8px; padding: 12px; }
    .actions .btn, .actions a, .actions form, .actions form button { width: 100%; text-align: center; }
    .card-body table th, .card-body table td { padding: 8px 6px; font-size: 13px; }
    .card-body { padding: 12px; }
    .card-header { padding: 10px 14px; }
    .container { padding: 0 8px; margin: 12px auto; }
    h3 { font-size: 16px; }
    h4 { font-size: 14px; }
    input[type=number] { max-width: 100%; }
    .day input { font-size: 14px; }
    .days-grid { gap: 4px; }
    .days-grid label { font-size: 11px; }
}

/* === Mobile estreito (< 380px) === */
@media (max-width: 379px) {
    nav a { font-size: 11px; padding: 6px 8px; }
    .btn { padding: 8px 10px; font-size: 13px; }
}
"""

NAV = """
<header>
<h1>Painel das Criancas</h1>
<nav>
<a href="{url1}" class="{a1}">Dashboard</a>
<a href="{url2}" class="{a2}">Limites</a>
<a href="{url3}" class="{a3}">Perfis</a>
<a href="{url4}" class="{a4}">Apps</a>
<a href="{url5}" class="{a5}">Atalhos Web</a>
<a href="{url6}" class="{a6}">Sites Bloqueados</a>
<a href="{url7}" class="{a7}">Creditos</a>
<a href="{url8}" class="{a8}">Sistema</a>
<a href="{url9}">Sair</a>
</nav>
</header>
"""


def navbar(active):
    return NAV.format(
        url1=url_for("index"), url2=url_for("limits_page"),
        url3=url_for("profiles_page"), url4=url_for("apps_page"),
        url5=url_for("shortcuts_page"), url6=url_for("blocklist_page"),
        url7=url_for("credits_page"), url8=url_for("system_page"),
        url9=url_for("logout"),
        a1="active" if active=="index" else "",
        a2="active" if active=="limits" else "",
        a3="active" if active=="profiles" else "",
        a4="active" if active=="apps" else "",
        a5="active" if active=="shortcuts" else "",
        a6="active" if active=="blocklist" else "",
        a7="active" if active=="credits" else "",
        a8="active" if active=="system" else "",
    )


# ============================================================
# Rotas
# ============================================================
@app.route("/login", methods=["GET", "POST"])
def login():
    err = None
    if request.method == "POST":
        u = request.form.get("username", "")
        p = request.form.get("password", "")
        import hashlib
        ph = hashlib.sha256(p.encode()).hexdigest()
        ok = False
        if u == CFG.get("username") and ph == CFG.get("password_hash"):
            ok = True
        for au, ah in CFG.get("additional_users", {}).items():
            if u == au and ph == ah:
                ok = True
                break
        if ok:
            session["logged_in"] = True
            return redirect(url_for("index"))
        err = "Usuario ou senha incorretos"
    html = f"""<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Login</title><style>{BASE_CSS}
body {{ display:flex; align-items:center; justify-content:center; height:100vh; }}
.box {{ background: white; padding: 40px; border-radius: 12px; width: 320px; box-shadow: 0 4px 20px rgba(0,0,0,0.1); }}
.box h1 {{ margin: 0 0 20px; }}
.box input {{ width:100%; margin: 6px 0; }}
.box button {{ width: 100%; padding: 12px; background: #4A90E2; color: white; border: none; border-radius: 6px; font-size: 16px; }}
</style></head><body>
<div class="box"><h1>Painel das Criancas</h1>
{f'<div class="error">{err}</div>' if err else ''}
<form method="post">
<input type="text" name="username" placeholder="Usuario" required>
<input type="password" name="password" placeholder="Senha" required>
<button type="submit">Entrar</button>
</form></div>

</body></html>"""
    return html


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/", methods=["GET"])
@login_required
def index():
    online = set(get_logged_in_users())
    kids = []
    for kid in CHILDREN:
        used = get_today_usage_minutes(kid)
        limit = get_today_limit_minutes(kid)
        pct = (used/limit*100) if limit else 0
        bc = "danger" if pct>=90 else ("warn" if pct>=70 else "")
        kids.append({"u": kid, "n": DISPLAY_NAMES[kid], "c": COLORS[kid],
                     "on": kid in online, "used": used, "limit": limit,
                     "pct": min(pct, 100), "bc": bc, "credits": get_credits(kid)})

    body = ""
    for k in kids:
        body += f"""<div class="card">
<div class="card-header" style="background:{k['c']}">
<h2>{k['n']} {'<span class="online">ONLINE</span>' if k['on'] else '<span class="offline">offline</span>'}</h2>
</div>
<div class="card-body">
<p><b>Tempo hoje:</b> {k['used']}/{k['limit']} min</p>
<div class="bar"><div class="bar-fill {k['bc']}" style="width:{k['pct']}%"></div></div>
<p><b>Creditos:</b> {k['credits']} min</p>
<p><b>Bonus ativo (decrementa enquanto usa):</b> <span style="color:#FF9800;font-weight:bold">{k.get("bonus_pool", 0)} min</span></p>
<form style="display:inline" method="post" action="{url_for('add_time', user=k['u'])}" onsubmit="return confirm('Confirma adicionar 15 min de bônus?')">
<input type="hidden" name="minutes" value="15">
<button class="btn btn-pri" type="submit">+15 min hoje</button></form>
<form style="display:inline" method="post" action="{url_for('add_credit', user=k['u'])}" onsubmit="return confirm('Confirma adicionar 30 min de bônus?')">
<input type="hidden" name="minutes" value="30">
<button class="btn btn-pri" type="submit">+30 credito</button></form>
<form style="display:inline" method="post" action="{url_for('block_now', user=k['u'])}">
<button class="btn btn-danger" type="submit">Bloquear</button></form>
<a class="btn btn-info" href="{url_for('detail', user=k['u'])}">Detalhes</a>
</div></div>"""

    reports = sorted([f.name for f in REPORTS_DIR.glob("*.html")], reverse=True)[:14] if REPORTS_DIR.exists() else []
    rep_html = "<ul>"
    for r in reports:
        rep_html += f"<li><a href='{url_for('view_report', name=r)}'>{r}</a></li>"
    if not reports: rep_html += "<li><i>Nenhum ainda</i></li>"
    rep_html += "</ul>"

    return f"""<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Painel</title>
<meta http-equiv="refresh" content="30"><style>{BASE_CSS}</style></head><body>
{navbar('index')}<div class="container">
<p style="color:#666">Atualiza a cada 30s. {datetime.now():%H:%M:%S}</p>
{body}
<h3>Relatorios diarios</h3>{rep_html}
</div></body></html>"""


@app.route("/limits", methods=["GET"])
@login_required
def limits_page():
    msg = session.pop("msg", None)
    err = session.pop("errs", None)
    body = ""
    for kid in CHILDREN:
        l = get_user_limits(kid)
        body += f"""<div class="card" id="{kid}">
<div class="card-header" style="background:{COLORS[kid]}"><h2>{DISPLAY_NAMES[kid]}</h2></div>
<div class="card-body">
<form method="post" action="{url_for('save_limits', user=kid)}">
<h4>Limites diarios (em minutos)</h4>
<div style="display:grid;grid-template-columns:repeat(7,1fr);gap:8px">
<div><label>Seg</label><input type="number" name="day_0" value="{l['daily_minutes'][0]}" style="width:100%"></div>
<div><label>Ter</label><input type="number" name="day_1" value="{l['daily_minutes'][1]}" style="width:100%"></div>
<div><label>Qua</label><input type="number" name="day_2" value="{l['daily_minutes'][2]}" style="width:100%"></div>
<div><label>Qui</label><input type="number" name="day_3" value="{l['daily_minutes'][3]}" style="width:100%"></div>
<div><label>Sex</label><input type="number" name="day_4" value="{l['daily_minutes'][4]}" style="width:100%"></div>
<div><label>Sab</label><input type="number" name="day_5" value="{l['daily_minutes'][5]}" style="width:100%"></div>
<div><label>Dom</label><input type="number" name="day_6" value="{l['daily_minutes'][6]}" style="width:100%"></div>
</div>
<h4>Limite semanal (auto-calculado)</h4>
<div class="row"><label>Total:</label><span style="font-weight:bold;color:#2196F3">{(sum(l['daily_minutes']) // 60)}h{(sum(l['daily_minutes']) % 60):02d} ({sum(l['daily_minutes'])} min)</span></div>
<h4>Horas permitidas</h4>
<div class="row">
<label>De:</label><input type="time" name="hour_start" value="{l['hours_start']:02d}:{l['hours_start_min']:02d}" required>
<label>ate:</label><input type="time" name="hour_end" value="{l['hours_end']:02d}:{l['hours_end_min']:02d}" required>
</div>
<button class="btn btn-pri" type="submit">Salvar limites de {DISPLAY_NAMES[kid]}</button>
</form></div></div>"""
    return f"""<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Limites</title><style>{BASE_CSS}</style></head>
<body>{navbar('limits')}<div class="container">
{f'<div class="success">{msg}</div>' if msg else ''}
{f'<div class="error">{"<br>".join(err)}</div>' if err else ''}
<div class="notice">Define quanto tempo cada criança pode usar por dia, total semanal e em quais horarios.</div>
{body}</div></body></html>"""


@app.route("/limits/<user>", methods=["POST"])
@login_required
def save_limits(user):
    if user not in CHILDREN: return "?", 404
    try:
        daily = [int(request.form.get(f"day_{i}", "60")) for i in range(7)]
        weekly = sum(daily)  # auto-calculado
        hs_str = request.form.get("hour_start", "14:00")
        he_str = request.form.get("hour_end", "19:00")
        if ":" in hs_str:
            hs, sm = (int(x) for x in hs_str.split(":")[:2])
        else:
            hs, sm = int(hs_str), 0
        if ":" in he_str:
            he, em = (int(x) for x in he_str.split(":")[:2])
        else:
            he, em = int(he_str), 0
    except:
        session["errs"] = ["Dados invalidos"]; return redirect(url_for("limits_page"))
    if (he, em) <= (hs, sm):
        session["errs"] = ["Hora final deve ser maior que inicial"]; return redirect(url_for("limits_page"))
    errs = set_user_limits(user, daily, weekly, hs, sm, he, em)
    # Refresh imediato: watcher atualiza state files, sync propaga pro Timekpr
    try:
        subprocess.run(["/usr/local/bin/kid-bonus-watcher.py"], timeout=10, capture_output=True)
    except: pass
    try:
        subprocess.run(["/usr/local/bin/kid-sync-timekpr.py"], timeout=15, capture_output=True)
    except: pass
    if errs: session["errs"] = errs
    else: session["msg"] = f"Limites de {DISPLAY_NAMES[user]} atualizados"
    return redirect(url_for("limits_page") + f"#{user}")


# === PERFIS ===
@app.route("/profiles", methods=["GET"])
@login_required
def profiles_page():
    msg = session.pop("msg", None)
    body = ""
    for kid in CHILDREN:
        c = load_kid_config(kid)
        photo_url = url_for("get_photo", user=kid) + f"?t={datetime.now().timestamp()}"
        body += f"""<div class="card" id="{kid}">
<div class="card-header" style="background:{COLORS[kid]}"><h2>{c.get('display_name', kid)}</h2></div>
<div class="card-body">
<div style="display:flex; gap:30px; align-items:flex-start">
<div><img src="{photo_url}" style="width:120px;height:120px;border-radius:60px;object-fit:cover;border:4px solid {COLORS[kid]}" onerror="this.src='https://via.placeholder.com/120';"></div>
<div style="flex:1">
<form method="post" action="{url_for('save_profile', user=kid)}" enctype="multipart/form-data">
<div class="row"><label>Nome:</label><input type="text" name="display_name" value="{c.get('display_name','')}"></div>
<div class="row"><label>Emoji:</label><input type="text" name="greeting_emoji" value="{c.get('greeting_emoji','')}"></div>
<div class="row"><label>Cor primaria:</label><input type="color" name="primary_color" value="{c.get('primary_color','#4A90E2')}"></div>
<div class="row"><label>Cor secundaria:</label><input type="color" name="secondary_color" value="{c.get('secondary_color','#7BB7F0')}"></div>
<div class="row"><label>Cor de fundo:</label><input type="color" name="background_color" value="{c.get('background_color','#E3F2FD')}"></div>
<div class="row"><label>Tamanho icone:</label><input type="number" name="icon_size" value="{c.get('icon_size',150)}" min="60" max="300"></div>
<div class="row"><label>Colunas:</label><input type="number" name="columns" value="{c.get('columns',5)}" min="2" max="10"></div>
<hr style="margin:14px 0;border:none;border-top:1px solid #eee">
<h4 style="margin:8px 0">Limite semanal de apps</h4>
<div class="row"><label>Ativar:</label><input type="checkbox" name="weekly_limit_enabled" value="1" {'checked' if c.get('weekly_limit_enabled') else ''}> <span style="font-size:14px">Limitar apps por dias distintos na semana</span></div>
<div class="row"><label>Dias permitidos:</label><input type="number" name="weekly_limit_days" value="{c.get('weekly_limit_days', 3)}" min="1" max="7" style="max-width:80px"> <span style="font-size:13px;color:#666">dias distintos que cada app pode ser aberto</span></div>
<div class="row"><label>Foto nova:</label><input type="file" name="photo" accept="image/jpeg,image/png"></div>
<button class="btn btn-pri" type="submit">Salvar perfil</button>
</form></div></div></div></div>"""
    return f"""<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Perfis</title><style>{BASE_CSS}</style></head>
<body>{navbar('profiles')}<div class="container">
{f'<div class="success">{msg}</div>' if msg else ''}
<div class="notice">Edite nome, emoji, cores e foto de cada crianca. As mudancas valem no proximo logout/login da crianca.</div>
{body}</div></body></html>"""


@app.route("/profiles/<user>", methods=["POST"])
@login_required
def save_profile(user):
    if user not in CHILDREN: return "?", 404
    c = load_kid_config(user)
    c["display_name"] = request.form.get("display_name", c.get("display_name", ""))
    c["greeting_emoji"] = request.form.get("greeting_emoji", "")
    c["primary_color"] = request.form.get("primary_color", "#4A90E2")
    c["secondary_color"] = request.form.get("secondary_color", "#7BB7F0")
    c["background_color"] = request.form.get("background_color", "#E3F2FD")
    try:
        c["icon_size"] = int(request.form.get("icon_size", 150))
        c["columns"] = int(request.form.get("columns", 5))
        c["weekly_limit_enabled"] = request.form.get("weekly_limit_enabled") == "1"
        c["weekly_limit_days"] = max(1, min(7, int(request.form.get("weekly_limit_days") or 3)))
    except:
        pass
    photo = request.files.get("photo")
    if photo and photo.filename:
        ext = ".jpg" if "jpeg" in photo.mimetype or photo.filename.lower().endswith(".jpg") or photo.filename.lower().endswith(".jpeg") else ".png"
        path = KID_LAUNCHER_PHOTOS / f"{user}{ext}"
        KID_LAUNCHER_PHOTOS.mkdir(parents=True, exist_ok=True)
        photo.save(str(path))
        os.chmod(str(path), 0o644)
        # Remove a outra extensao se existir
        other = KID_LAUNCHER_PHOTOS / f"{user}{'.png' if ext=='.jpg' else '.jpg'}"
        if other.exists():
            other.unlink()
    save_kid_config(user, c)
    session["msg"] = f"Perfil de {DISPLAY_NAMES[user]} atualizado"
    return redirect(url_for("profiles_page") + f"#{user}")


@app.route("/photo/<user>")
@login_required
def get_photo(user):
    if user not in CHILDREN: return "?", 404
    for ext in [".jpg", ".png"]:
        p = KID_LAUNCHER_PHOTOS / f"{user}{ext}"
        if p.exists():
            return send_file(str(p))
    return "Sem foto", 404


# === APPS ===
@app.route("/apps", methods=["GET"])
@login_required
def apps_page():
    msg = session.pop("msg", None)
    selected = request.args.get("kid", "victor")
    if selected not in CHILDREN: selected = "victor"
    c = load_kid_config(selected)
    current_apps = c.get("apps", [])
    current_ids = {a.get("desktop_file") for a in current_apps if a.get("desktop_file")}
    all_apps = list_all_apps()
    available = [a for a in all_apps if a["id"] not in current_ids]

    tab_html = ""
    for kid in CHILDREN:
        active = "background:" + COLORS[kid] + ";color:white" if kid==selected else "background:#eee;color:#333"
        tab_html += f"<a href='{url_for('apps_page')}?kid={kid}' style='{active};padding:10px 20px;border-radius:6px;text-decoration:none;margin-right:8px'>{DISPLAY_NAMES[kid]}</a>"

    cur_html = "".join([
        f"<tr><td>{a.get('name','?')}</td><td><code style='font-size:12px'>{a.get('desktop_file','?')}</code></td>"
        f"<td><form method='post' action='{url_for('apps_remove', user=selected)}' style='display:inline'>"
        f"<input type='hidden' name='desktop_file' value='{a.get('desktop_file','')}'>"
        f"<button class='btn btn-danger' type='submit'>Remover</button></form></td></tr>"
        for a in current_apps
    ])

    avail_html = "".join([
        f"<tr><td>{a['name']}</td><td><code style='font-size:12px'>{a['id']}</code></td>"
        f"<td style='font-size:12px;color:#666'>{a.get('comment','')[:60]}</td>"
        f"<td><form method='post' action='{url_for('apps_add', user=selected)}' style='display:inline'>"
        f"<input type='hidden' name='desktop_file' value='{a['id']}'>"
        f"<input type='hidden' name='name' value='{a['name']}'>"
        f"<input type='hidden' name='comment' value='{a.get('comment','')[:80]}'>"
        f"<button class='btn btn-pri' type='submit'>Adicionar</button></form></td></tr>"
        for a in available
    ])

    return f"""<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Apps</title><style>{BASE_CSS}</style></head>
<body>{navbar('apps')}<div class="container">
{f'<div class="success">{msg}</div>' if msg else ''}
<div style="margin-bottom:20px">{tab_html}</div>
<div class="card"><div class="card-header" style="background:{COLORS[selected]}"><h2>Apps de {DISPLAY_NAMES[selected]} ({len(current_apps)})</h2></div>
<div class="card-body"><table>
<tr><th>Nome</th><th>ID Desktop</th><th></th></tr>{cur_html}
</table></div></div>
<div class="card"><div class="card-header" style="background:#666"><h2>Apps disponiveis ({len(available)})</h2></div>
<div class="card-body"><table>
<tr><th>Nome</th><th>ID Desktop</th><th>Descricao</th><th></th></tr>{avail_html}
</table></div></div>
</div></body></html>"""


@app.route("/apps/<user>/add", methods=["POST"])
@login_required
def apps_add(user):
    if user not in CHILDREN: return "?", 404
    df = request.form.get("desktop_file", "")
    name = request.form.get("name", df)
    comment = request.form.get("comment", "")
    c = load_kid_config(user)
    c.setdefault("apps", [])
    if not any(a.get("desktop_file") == df for a in c["apps"]):
        c["apps"].append({"name": name, "desktop_file": df, "comment": comment})
        save_kid_config(user, c)
    session["msg"] = f"'{name}' adicionado a {DISPLAY_NAMES[user]}"
    return redirect(url_for("apps_page") + f"?kid={user}")


@app.route("/apps/<user>/remove", methods=["POST"])
@login_required
def apps_remove(user):
    if user not in CHILDREN: return "?", 404
    df = request.form.get("desktop_file", "")
    c = load_kid_config(user)
    c["apps"] = [a for a in c.get("apps", []) if a.get("desktop_file") != df]
    save_kid_config(user, c)
    session["msg"] = f"App removido de {DISPLAY_NAMES[user]}"
    return redirect(url_for("apps_page") + f"?kid={user}")


# === SHORTCUTS ===
@app.route("/shortcuts", methods=["GET"])
@login_required
def shortcuts_page():
    msg = session.pop("msg", None)
    selected = request.args.get("kid", "victor")
    if selected not in CHILDREN: selected = "victor"
    c = load_kid_config(selected)
    shortcuts = c.get("shortcuts", [])

    tab_html = ""
    for kid in CHILDREN:
        active = "background:" + COLORS[kid] + ";color:white" if kid==selected else "background:#eee;color:#333"
        tab_html += f"<a href='{url_for('shortcuts_page')}?kid={kid}' style='{active};padding:10px 20px;border-radius:6px;text-decoration:none;margin-right:8px'>{DISPLAY_NAMES[kid]}</a>"

    cur_html = ""
    for i, s in enumerate(shortcuts):
        # Extrai a URL do exec
        m = re.search(r"--app=(\S+)", s.get("exec", ""))
        url = m.group(1) if m else s.get("exec", "")[:80]
        cur_html += f"""<tr><td>{s.get('name','?')}</td><td style='font-size:12px;color:#666'><a href='{url}' target='_blank'>{url[:80]}</a></td>
<td><form method='post' action='{url_for('shortcut_remove', user=selected)}' style='display:inline'>
<input type='hidden' name='index' value='{i}'>
<button class='btn btn-danger' type='submit'>Remover</button></form></td></tr>"""

    return f"""<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Atalhos Web</title><style>{BASE_CSS}</style></head>
<body>{navbar('shortcuts')}<div class="container">
{f'<div class="success">{msg}</div>' if msg else ''}
<div style="margin-bottom:20px">{tab_html}</div>
<div class="card"><div class="card-header" style="background:{COLORS[selected]}"><h2>Atalhos de {DISPLAY_NAMES[selected]} ({len(shortcuts)})</h2></div>
<div class="card-body">
<form method="post" action="{url_for('shortcut_add', user=selected)}" style="border:2px dashed #ccc;padding:14px;border-radius:8px;margin-bottom:18px">
<h4 style="margin-top:0">Adicionar novo atalho</h4>
<div class="row"><label>Nome:</label><input type="text" name="name" required placeholder="Ex: YouTube Kids" style="flex:1"></div>
<div class="row"><label>URL:</label><input type="url" name="url" required placeholder="https://..." style="flex:1"></div>
<div class="row"><label>Descricao:</label><input type="text" name="comment" placeholder="(opcional)" style="flex:1"></div>
<button class="btn btn-pri" type="submit">Adicionar atalho</button>
</form>
<table><tr><th>Nome</th><th>URL</th><th></th></tr>{cur_html}</table>
</div></div></div></body></html>"""


@app.route("/shortcuts/<user>/add", methods=["POST"])
@login_required
def shortcut_add(user):
    if user not in CHILDREN: return "?", 404
    name = request.form.get("name", "Atalho")
    url = request.form.get("url", "")
    comment = request.form.get("comment", "")
    c = load_kid_config(user)
    c.setdefault("shortcuts", []).append({
        "name": name,
        "exec": f"google-chrome --start-maximized --app={url} --user-data-dir=/home/{user}/.config/chrome-{user}",
        "icon": "applications-games",
        "comment": comment
    })
    save_kid_config(user, c)
    session["msg"] = f"Atalho '{name}' adicionado"
    return redirect(url_for("shortcuts_page") + f"?kid={user}")


@app.route("/shortcuts/<user>/remove", methods=["POST"])
@login_required
def shortcut_remove(user):
    if user not in CHILDREN: return "?", 404
    try:
        idx = int(request.form.get("index", "-1"))
    except:
        return redirect(url_for("shortcuts_page", kid=user))
    c = load_kid_config(user)
    if 0 <= idx < len(c.get("shortcuts", [])):
        del c["shortcuts"][idx]
        save_kid_config(user, c)
        session["msg"] = "Atalho removido"
    return redirect(url_for("shortcuts_page") + f"?kid={user}")


# === BLOCKLIST ===
@app.route("/blocklist", methods=["GET", "POST"])
@login_required
def blocklist_page():
    msg = session.pop("msg", None)
    if request.method == "POST":
        action = request.form.get("action", "")
        if action == "add":
            new_dom = request.form.get("domain", "").strip().lower()
            if new_dom:
                domains = read_blocklist()
                domains.append(new_dom)
                write_blocklist(domains)
                applied = apply_blocklist()
                session["msg"] = f"'{new_dom}' adicionado. Total: {applied}"
        elif action == "remove":
            d = request.form.get("domain", "")
            domains = [x for x in read_blocklist() if x != d]
            write_blocklist(domains)
            applied = apply_blocklist()
            session["msg"] = f"'{d}' removido. Total: {applied}"
        elif action == "bulk":
            text = request.form.get("domains", "")
            new_domains = [l.strip() for l in text.split("\n") if l.strip() and not l.strip().startswith("#")]
            write_blocklist(new_domains)
            applied = apply_blocklist()
            session["msg"] = f"Lista atualizada. Total: {applied}"
        return redirect(url_for("blocklist_page"))

    domains = read_blocklist()
    rows = "".join([
        f"<tr><td><code>{d}</code></td><td><form method='post' style='display:inline'>"
        f"<input type='hidden' name='action' value='remove'>"
        f"<input type='hidden' name='domain' value='{d}'>"
        f"<button class='btn btn-danger' type='submit'>X</button></form></td></tr>"
        for d in domains
    ])
    return f"""<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Blocklist</title><style>{BASE_CSS}</style></head>
<body>{navbar('blocklist')}<div class="container">
{f'<div class="success">{msg}</div>' if msg else ''}
<div class="notice">Sites listados aqui sao bloqueados em <code>/etc/hosts</code> (impede acesso por qualquer navegador).</div>
<div class="card"><div class="card-header" style="background:#F44336"><h2>Sites Bloqueados ({len(domains)})</h2></div>
<div class="card-body">
<form method="post" style="margin-bottom:18px;display:flex;gap:10px;align-items:center">
<input type="hidden" name="action" value="add">
<input type="text" name="domain" placeholder="exemplo.com" required style="flex:1">
<button class="btn btn-pri" type="submit">Bloquear</button>
</form>
<details><summary style="cursor:pointer;color:#2196F3;margin-bottom:10px">Editar lista completa (em texto)</summary>
<form method="post"><input type="hidden" name="action" value="bulk">
<textarea name="domains" rows="15" style="width:100%;font-family:monospace">{chr(10).join(domains)}</textarea>
<button class="btn btn-warn" type="submit">Salvar lista completa</button></form>
</details>
<h4 style="margin-top:18px">Lista atual</h4>
<table><tr><th>Dominio</th><th></th></tr>{rows}</table>
</div></div></div></body></html>"""


# === CREDITOS ===
@app.route("/credits")
@login_required
def credits_page():
    body = ""
    for kid in CHILDREN:
        bal = get_credits(kid)
        hist = get_credit_history(kid, 30)
        rows = "".join([
            f"<tr><td>{h['created_at'][:16]}</td><td style='color:{'#4CAF50' if h['delta_minutes']>0 else '#F44336'}'>"
            f"{'+' if h['delta_minutes']>0 else ''}{h['delta_minutes']} min</td><td>{h.get('reason','-')}</td></tr>"
            for h in hist
        ])
        if not rows: rows = "<tr><td colspan='3' style='text-align:center;color:#999'>Sem transacoes</td></tr>"
        body += f"""<div class="card">
<div class="card-header" style="background:{COLORS[kid]}"><h2>{DISPLAY_NAMES[kid]} - Saldo: {bal} min</h2></div>
<div class="card-body">
<div style="display:flex;gap:8px;margin-bottom:14px;flex-wrap:wrap">
<form method="post" action="{url_for('credit_add')}" style="display:flex;gap:8px;align-items:center;flex:1;min-width:280px;border:2px solid #4CAF50;padding:8px;border-radius:8px">
<input type="hidden" name="user" value="{kid}">
<input type="number" name="minutes" placeholder="Min" required min="1" style="width:80px">
<input type="text" name="reason" placeholder="Motivo (opcional)" style="flex:1;min-width:120px">
<button class="btn btn-pri" type="submit">+ Adicionar</button>
</form>
<form method="post" action="{url_for('credit_remove')}" style="display:flex;gap:8px;align-items:center;flex:1;min-width:280px;border:2px solid #F44336;padding:8px;border-radius:8px">
<input type="hidden" name="user" value="{kid}">
<input type="number" name="minutes" placeholder="Min" required min="1" style="width:80px">
<input type="text" name="reason" placeholder="Motivo (opcional)" style="flex:1;min-width:120px">
<button class="btn btn-danger" type="submit">- Remover</button>
</form>
</div>
<table><tr><th>Data</th><th>Variacao</th><th>Motivo</th></tr>{rows}</table>
</div></div>"""
    return f"""<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Creditos</title><style>{BASE_CSS}</style></head>
<body>{navbar('credits')}<div class="container">
<div class="notice">Creditos sao "minutos extras" que ficam guardados pra ser usados quando a crianca esgotar o limite diario.</div>
{body}</div></body></html>"""


@app.route("/credits/add", methods=["POST"])
@login_required
def credit_add():
    user = request.form.get("user", "")
    if user not in CHILDREN: return "?", 404
    try:
        minutes = abs(int(request.form.get("minutes", "0")))
        if minutes <= 0:
            return redirect(url_for("credits_page"))
        reason = request.form.get("reason", "Adicao manual")
        add_credits(user, minutes, reason)
        with db() as conn:
            conn.execute("UPDATE bonus_pool SET bonus_time = bonus_time + ?, last_updated=datetime('now','localtime') WHERE user=?", (minutes, user))
        try:
            subprocess.run(["/usr/local/bin/kid-bonus-watcher.py"], timeout=10, capture_output=True)
        except: pass
        session["msg"] = "+" + str(minutes) + " min adicionados a " + DISPLAY_NAMES[user]
    except Exception as e:
        print("[ERRO credit_add]: " + str(e), file=sys.stderr)
        session["msg"] = "Erro: " + str(e)
    return redirect(url_for("credits_page"))
    if minutes <= 0:
        return redirect(url_for("credits_page"))
    reason = request.form.get("reason", "Adicao manual")
    add_credits(user, minutes, reason)
    with db() as conn:
        conn.execute("UPDATE bonus_pool SET bonus_time = bonus_time + ?, last_updated=datetime('now','localtime') WHERE user=?", (minutes, user))
        new_total = conn.execute("SELECT bonus_time FROM bonus_pool WHERE user=?", (user,)).fetchone()[0]
    session["msg"] = "+" + str(minutes) + " min adicionados a " + DISPLAY_NAMES[user]
    return redirect(url_for("credits_page"))


@app.route("/credits/remove", methods=["POST"])
@login_required
def credit_remove():
    user = request.form.get("user", "")
    if user not in CHILDREN: return "?", 404
    try:
        minutes = abs(int(request.form.get("minutes", "0")))
        if minutes <= 0:
            return redirect(url_for("credits_page"))
        reason = request.form.get("reason", "Remocao manual")
        with db() as conn:
            current = conn.execute("SELECT bonus_time FROM bonus_pool WHERE user=?", (user,)).fetchone()[0]
            actually_removed = min(minutes, current)
            new_total = max(0, current - minutes)
            conn.execute("UPDATE bonus_pool SET bonus_time=?, last_updated=datetime('now','localtime') WHERE user=?", (new_total, user))
        if actually_removed > 0:
            add_credits(user, -actually_removed, reason)
        try:
            subprocess.run(["/usr/local/bin/kid-bonus-watcher.py"], timeout=10, capture_output=True)
        except: pass
        session["msg"] = "-" + str(actually_removed) + " min removidos de " + DISPLAY_NAMES[user]
    except Exception as e:
        print("[ERRO credit_remove]: " + str(e), file=sys.stderr)
        session["msg"] = "Erro: " + str(e)
    return redirect(url_for("credits_page"))
    if minutes <= 0:
        return redirect(url_for("credits_page"))
    reason = request.form.get("reason", "Remocao manual")
    with db() as conn:
        current = conn.execute("SELECT bonus_time FROM bonus_pool WHERE user=?", (user,)).fetchone()[0]
        actually_removed = min(minutes, current)
        new_total = max(0, current - minutes)
        conn.execute("UPDATE bonus_pool SET bonus_time=?, last_updated=datetime('now','localtime') WHERE user=?", (new_total, user))
    if actually_removed > 0:
        add_credits(user, -actually_removed, reason)
    session["msg"] = "-" + str(actually_removed) + " min removidos de " + DISPLAY_NAMES[user]
    return redirect(url_for("credits_page"))
    reason = request.form.get("reason", "Manual via painel")
    add_credits(user, minutes, reason)
    if minutes > 0:
        save_user_hours(user)
        expand_hours_24h(user)
    try:
        subprocess.run(["timekpra", "--settimeleft", user, "+", str(minutes * 60)],
                       capture_output=True, timeout=5)
    except Exception as e:
        print("[ERRO] aplicar tempo: " + str(e), file=sys.stderr)
    if minutes > 0:
        with db() as conn:
            conn.execute("UPDATE bonus_pool SET bonus_time = bonus_time + ?, last_updated=datetime('now','localtime') WHERE user=?", (minutes, user))
    return redirect(url_for("credits_page"))
    reason = request.form.get("reason", "Manual via painel")
    add_credits(user, minutes, reason)
    if minutes > 0:
        save_user_hours(user)
        expand_hours_24h(user)
    try:
        subprocess.run(["timekpra", "--settimeleft", user, "+", str(minutes * 60)],
                       capture_output=True, timeout=5)
    except Exception as e:
        print("[ERRO] aplicar tempo: " + str(e), file=sys.stderr)
    if minutes > 0:
        with db() as conn:
            conn.execute("UPDATE bonus_pool SET bonus_time = bonus_time + ?, last_updated=datetime('now','localtime') WHERE user=?", (minutes, user))
    return redirect(url_for("credits_page"))
    reason = request.form.get("reason", "Manual via painel")
    # Registra no historico
    add_credits(user, minutes, reason)
    # Aplica no Timekpr (positivo adiciona, negativo subtrai)
    try:
        subprocess.run(["timekpra", "--settimeleft", user, "+", str(minutes * 60)],
                       capture_output=True, timeout=5)
    except Exception as e:
        print("[ERRO] aplicar tempo: " + str(e), file=sys.stderr)
    return redirect(url_for("credits_page"))


# === SISTEMA ===
@app.route("/system")
@login_required
def system_page():
    msg = session.pop("msg", None)
    info = system_info()
    info_rows = "".join([f"<tr><td>{k}</td><td><code>{v}</code></td></tr>" for k, v in info.items()])
    return f"""<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Sistema</title><style>{BASE_CSS}</style></head>
<body>{navbar('system')}<div class="container">
{f'<div class="success">{msg}</div>' if msg else ''}
<div class="card"><div class="card-header" style="background:#666"><h2>Informacoes do Sistema</h2></div>
<div class="card-body"><table>{info_rows}</table></div></div>
<div class="card"><div class="card-header" style="background:#FF9800"><h2>Acoes do Sistema</h2></div>
<div class="card-body">
<form method="post" action="{url_for('system_action')}" style="display:inline" onsubmit="return confirm('Reiniciar serviço de painel?')">
<input type="hidden" name="action" value="restart_dashboard">
<button class="btn btn-warn" type="submit">Reiniciar painel</button>
</form>
<form method="post" action="{url_for('system_action')}" style="display:inline" onsubmit="return confirm('Reiniciar Timekpr?')">
<input type="hidden" name="action" value="restart_timekpr">
<button class="btn btn-warn" type="submit">Reiniciar Timekpr</button>
</form>
<form method="post" action="{url_for('system_action')}" style="display:inline" onsubmit="return confirm('REINICIAR O PC INTEIRO?')">
<input type="hidden" name="action" value="reboot">
<button class="btn btn-danger" type="submit">Reiniciar PC</button>
</form>
<form method="post" action="{url_for('system_action')}" style="display:inline" onsubmit="return confirm('DESLIGAR o PC?')">
<input type="hidden" name="action" value="shutdown">
<button class="btn btn-danger" type="submit">Desligar PC</button>
</form>
</div></div>
</div></body></html>"""


@app.route("/system/action", methods=["POST"])
@login_required
def system_action():
    action = request.form.get("action", "")
    try:
        if action == "restart_dashboard":
            subprocess.Popen(["systemctl", "restart", "kid-dashboard"])
            session["msg"] = "Painel reiniciando..."
        elif action == "restart_timekpr":
            subprocess.run(["systemctl", "restart", "timekpr"], capture_output=True, timeout=5)
            session["msg"] = "Timekpr reiniciado"
        elif action == "reboot":
            subprocess.Popen(["shutdown", "-r", "now"])
        elif action == "shutdown":
            subprocess.Popen(["shutdown", "-h", "now"])
    except Exception as e:
        session["msg"] = "Erro: " + str(e)
    return redirect(url_for("system_page"))


# === Acoes existentes ===
@app.route("/add-time/<user>", methods=["POST"])
@login_required
def add_time(user):
    if user not in CHILDREN: return "?", 404
    try:
        minutes = int(request.form.get("minutes", 15))
        add_credits(user, minutes, "Bonus rapido (+15) via painel")
        with db() as conn:
            conn.execute("UPDATE bonus_pool SET bonus_time = bonus_time + ?, last_updated=datetime('now','localtime') WHERE user=?", (minutes, user))
        try:
            subprocess.run(["/usr/local/bin/kid-bonus-watcher.py"], timeout=10, capture_output=True)
        except: pass
    except Exception as e:
        print("[ERRO add_time]: " + str(e), file=sys.stderr)
    return redirect(url_for("index"))


@app.route("/add-credit/<user>", methods=["POST"])
@login_required
def add_credit(user):
    if user not in CHILDREN: return "?", 404
    try:
        minutes = int(request.form.get("minutes", 30))
        add_credits(user, minutes, "Bonus via painel")
        with db() as conn:
            conn.execute("UPDATE bonus_pool SET bonus_time = bonus_time + ?, last_updated=datetime('now','localtime') WHERE user=?", (minutes, user))
        # Trigger watcher pra atualizar state file imediato
        try:
            subprocess.run(["/usr/local/bin/kid-bonus-watcher.py"], timeout=10, capture_output=True)
        except: pass
    except Exception as e:
        print("[ERRO add_credit]: " + str(e), file=sys.stderr)
    return redirect(url_for("index"))


@app.route("/block/<user>", methods=["POST"])
@login_required
def block_now(user):
    if user not in CHILDREN: return "?", 404
    try:
        subprocess.run(["pkill", "-KILL", "-u", user], capture_output=True, timeout=3)
    except:
        pass
    return redirect(url_for("index"))


@app.route("/detail/<user>")
@login_required
def detail(user):
    if user not in CHILDREN: return "?", 404
    log = Path(f"/home/{user}/.kid-launcher/launches.log")
    lines = []
    if log.exists():
        with open(log) as f:
            lines = f.readlines()[-50:]
    launches_html = "<pre style='background:white;padding:20px;border-radius:8px;overflow-x:auto'>" + "".join(lines) + "</pre>"
    today = date.today()
    year, week, _ = today.isocalendar()
    week_start = date.fromisocalendar(year, week, 1).isoformat()
    week_end   = date.fromisocalendar(year, week, 7).isoformat()
    usage_rows = ""
    try:
        cfg_u = load_kid_config(user)
        limit = cfg_u.get("weekly_limit_days", 3)
        enabled = cfg_u.get("weekly_limit_enabled", False)
        with db() as conn:
            rows2 = conn.execute(
                "SELECT app_name, COUNT(DISTINCT used_date) as days, "
                "GROUP_CONCAT(used_date) as dates "
                "FROM app_usage WHERE user=? AND used_date>=? AND used_date<=? "
                "GROUP BY app_name ORDER BY days DESC",
                (user, week_start, week_end)
            ).fetchall()
        for r in rows2:
            days = r["days"]; dates = r["dates"] or ""
            if enabled and days >= limit:
                badge = "<span style='color:#F44336;font-weight:bold'>\U0001f512 bloqueado</span>"
            elif enabled:
                badge = f"<span style='color:#4CAF50'>\u2713 {limit - days} dia(s) restante(s)</span>"
            else:
                badge = "<span style='color:#999'>sem limite</span>"
            usage_rows += f"<tr><td>{r['app_name']}</td><td style='text-align:center'><b>{days}</b>/{limit if enabled else '&infin;'}</td><td>{badge}</td><td style='font-size:12px;color:#666'>{dates}</td></tr>"
    except Exception as e:
        usage_rows = f"<tr><td colspan='4'>Erro: {e}</td></tr>"
    if not usage_rows:
        usage_rows = "<tr><td colspan='4' style='text-align:center;color:#999'>Nenhum app registrado esta semana</td></tr>"
    col = COLORS[user]
    body = (
        f"<div class='card'><div class='card-header' style='background:{col}'>"
        f"<h2>Uso de apps ({week_start} \u2014 {week_end})</h2></div>"
        f"<div class='card-body'><table><tr><th>App</th><th>Dias usados</th><th>Status</th><th>Datas</th></tr>"
        f"{usage_rows}</table></div></div>"
        f"<div class='card' style='margin-top:12px'><div class='card-header' style='background:#555'>"
        f"<h2>\u00daltimos lan\u00e7amentos</h2></div><div class='card-body'>{launches_html}</div></div>"
    )
    return f"<!DOCTYPE html><html><head><meta charset='UTF-8'><style>{BASE_CSS}</style></head>"\
           f"<body>{navbar('index')}<div class='container'><h2>Detalhes de {DISPLAY_NAMES[user]}</h2>{body}</div></body></html>"


@app.route("/report/<name>")
@login_required
def view_report(name):
    if "/" in name or ".." in name: return "?", 400
    p = REPORTS_DIR / name
    if not p.exists(): return "Nao encontrado", 404
    return p.read_text()




def _get_bonus_pool(user):
    try:
        with db() as conn:
            row = conn.execute("SELECT bonus_time FROM bonus_pool WHERE user=?", (user,)).fetchone()
            return row[0] if row else 0
    except Exception:
        return 0




def time_range_to_timekpr(start_h, start_m, end_h, end_m):
    """Converte 14:30-18:30 -> '14[30-59];15;16;17;18[0-30]'."""
    if start_h == end_h:
        if end_m > start_m:
            return str(start_h) + "[" + str(start_m) + "-" + str(end_m - 1) + "]"
        return ""
    parts = []
    if start_m == 0:
        parts.append(str(start_h))
    else:
        parts.append(str(start_h) + "[" + str(start_m) + "-59]")
    for h in range(start_h + 1, end_h):
        parts.append(str(h))
    if end_m == 0:
        pass
    elif end_m >= 60:
        parts.append(str(end_h))
    else:
        parts.append(str(end_h) + "[0-" + str(end_m - 1) + "]")
    return ";".join(parts)


def timekpr_to_time_range(hours_str):
    """Converte '14[30-59];15;16;17;18[0-30]' -> (14, 30, 18, 31)."""
    parts = [p.strip() for p in hours_str.split(";") if p.strip()]
    if not parts:
        return (0, 0, 24, 0)
    first = parts[0]
    if "[" in first:
        hs, rs = first.split("[", 1)
        rs = rs.rstrip("]")
        start_h = int(hs)
        start_m = int(rs.split("-")[0])
    else:
        start_h = int(first)
        start_m = 0
    last = parts[-1]
    if "[" in last:
        hs, rs = last.split("[", 1)
        rs = rs.rstrip("]")
        end_h = int(hs)
        end_inner = int(rs.split("-")[1])
        end_m = end_inner + 1
    else:
        end_h = int(last) + 1
        end_m = 0
    return (start_h, start_m, end_h, end_m)


if __name__ == "__main__":
    init_db()
    print(f"Servidor v3 iniciando em {CFG.get('host')}:{CFG.get('port')}")
    app.run(host=CFG.get("host","0.0.0.0"), port=CFG.get("port",5000), debug=False)
