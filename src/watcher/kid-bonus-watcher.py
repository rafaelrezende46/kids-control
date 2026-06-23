#!/usr/bin/env python3
"""
Watcher (1x/min) - bonus soberano:
- bonus > 0: consome bonus (ignora horario e limite diario)
- bonus = 0: valida horario + regular
"""
import sqlite3, subprocess, json, sys, os
from pathlib import Path
from datetime import date, datetime

DB = Path("/var/lib/kid-dashboard/credits.db")
KID_CONFIG = Path("/var/lib/kid-dashboard/kid-config.json")
PUBLIC_DIR = Path("/var/lib/kid-dashboard/public")
LAST_ONLINE = Path("/var/lib/kid-dashboard/last-online.json")
KIDS = ["victor", "lavinia", "nathally"]


def log(msg):
    print(datetime.now().isoformat() + " " + msg, flush=True)


def logged_in_users():
    try:
        r = subprocess.run(["who"], capture_output=True, text=True, timeout=3)
        out = set()
        for line in r.stdout.split("\n"):
            parts = line.split()
            if parts and parts[0] in KIDS:
                out.add(parts[0])
        return out
    except Exception as e:
        log("[ERRO] logged_in_users: " + str(e))
        return set()


def write_state_file(user, mode, minutes_remaining, bonus_time):
    try:
        PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
        f = PUBLIC_DIR / ("state-" + user + ".json")
        data = {"mode": mode, "minutes_remaining": minutes_remaining, "bonus_time": bonus_time}
        f.write_text(json.dumps(data))
        os.chmod(str(f), 0o644)
    except Exception as e:
        log("[ERRO] write_state " + user + ": " + str(e))


def get_kid_config():
    if not KID_CONFIG.exists():
        log("[ERRO] kid-config.json nao existe em " + str(KID_CONFIG))
        return {}
    try:
        return json.loads(KID_CONFIG.read_text())
    except Exception as e:
        log("[ERRO] kid-config.json malformado: " + str(e))
        return {}


def is_in_scheduled_hours(user, cfg):
    user_cfg = cfg.get(user, {})
    hours = user_cfg.get("hours", {})
    weekday = datetime.now().isoweekday()
    today_hours = hours.get(str(weekday), "")
    if not today_hours:
        return False
    current_hour = datetime.now().hour
    for part in today_hours.split(";"):
        part = part.strip()
        if not part:
            continue
        if "[" in part:
            h = int(part.split("[")[0])
        else:
            try:
                h = int(part)
            except:
                continue
        if h == current_hour:
            return True
    return False


def get_scheduled_hours_str(user, cfg):
    user_cfg = cfg.get(user, {})
    hours = user_cfg.get("hours", {})
    weekday = datetime.now().isoweekday()
    return hours.get(str(weekday), "(nao configurado)")


def get_daily_limit_minutes(user, cfg):
    user_cfg = cfg.get(user, {})
    limits = user_cfg.get("daily_limits_seconds", [3600] * 7)
    weekday = datetime.now().weekday()
    if weekday < len(limits):
        return limits[weekday] // 60
    return 60


def read_last_online():
    try:
        if LAST_ONLINE.exists():
            return set(json.loads(LAST_ONLINE.read_text()))
    except Exception as e:
        log("[ERRO] read_last_online: " + str(e))
    return set()


def write_last_online(online):
    try:
        LAST_ONLINE.write_text(json.dumps(list(online)))
        os.chmod(str(LAST_ONLINE), 0o644)
    except Exception as e:
        log("[ERRO] write_last_online: " + str(e))


def force_logout(user, reason=""):
    try:
        try:
            uid = subprocess.run(["id", "-u", user], capture_output=True, text=True, timeout=2).stdout.strip()
            env = os.environ.copy()
            env["DISPLAY"] = ":0"
            env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/run/user/" + uid + "/bus"
            subprocess.Popen(
                ["sudo", "-u", user, "-E", "notify-send", "-u", "critical",
                 "Tempo esgotado", reason or "Logoff em alguns segundos"],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        except Exception as e:
            log("[AVISO] notify-send falhou para " + user + ": " + str(e))
        import time
        time.sleep(3)
        r = subprocess.run(["pkill", "-KILL", "-u", user], capture_output=True, timeout=3)
        if r.returncode == 0:
            log("[LOGOUT FORCADO] " + user + " | motivo: " + reason + " | pkill ok")
        else:
            log("[LOGOUT FORCADO] " + user + " | motivo: " + reason + " | pkill rc=" + str(r.returncode) + " (usuario ja saiu?)")
    except Exception as e:
        log("[ERRO] force_logout " + user + ": " + str(e))


def main():
    online = logged_in_users()
    today_str = date.today().isoformat()
    now_h = datetime.now().hour
    now_m = datetime.now().minute
    now_str = str(now_h) + "h" + str(now_m).zfill(2)

    # Detectar logins/logouts voluntarios comparando com execucao anterior
    prev_online = read_last_online()
    for u in sorted(online - prev_online):
        log("[LOGIN] " + u)
    for u in sorted(prev_online - online):
        log("[LOGOUT VOLUNTARIO] " + u)
    write_last_online(online)

    log("[TICK] online: " + (str(sorted(online)) if online else "[]"))

    cfg = get_kid_config()
    if not cfg:
        log("[AVISO] config vazia, abortando tick")
        return

    with sqlite3.connect(str(DB)) as conn:
        conn.row_factory = sqlite3.Row
        for kid in KIDS:
            try:
                row = conn.execute(
                    "SELECT bonus_time, regular_used_today, last_reset_date FROM bonus_pool WHERE user=?",
                    (kid,)
                ).fetchone()
            except Exception as e:
                log("[ERRO] DB query " + kid + ": " + str(e))
                continue

            if not row:
                log("[AVISO] " + kid + " sem linha no DB bonus_pool")
                continue

            bonus = row["bonus_time"]
            regular_used = row["regular_used_today"]
            last_reset = row["last_reset_date"]

            # Reset diario
            if last_reset != today_str:
                log("[DAILY RESET] " + kid + " | bonus_anterior=" + str(bonus) + " regular_usado=" + str(regular_used))
                bonus = 0
                regular_used = 0
                conn.execute(
                    "UPDATE bonus_pool SET bonus_time=0, regular_used_today=0, last_reset_date=?, last_updated=datetime('now','localtime') WHERE user=?",
                    (today_str, kid))
                conn.execute("DELETE FROM credit_transactions WHERE date(created_at) < ?", (today_str,))

            limit_min = get_daily_limit_minutes(kid, cfg)
            regular_remaining = max(0, limit_min - regular_used)
            horario_cfg = get_scheduled_hours_str(kid, cfg)

            # Determina modo atual (bonus tem prioridade)
            if bonus > 0:
                state_mode = "bonus"
                state_value = bonus
            elif regular_remaining > 0:
                state_mode = "regular"
                state_value = regular_remaining
            else:
                state_mode = "esgotado"
                state_value = 0
            write_state_file(kid, state_mode, state_value, bonus)

            log("[STATUS] " + kid
                + " | bonus=" + str(bonus)
                + " regular=" + str(regular_used) + "/" + str(limit_min)
                + " restante=" + str(regular_remaining)
                + " mode=" + state_mode
                + " horario=" + horario_cfg
                + " agora=" + now_str)

            if kid not in online:
                continue

            # BONUS E SOBERANO: se ha bonus, consome ignorando horario e limite diario
            if bonus > 0:
                new_bonus = max(0, bonus - 1)
                conn.execute(
                    "UPDATE bonus_pool SET bonus_time=?, last_updated=datetime('now','localtime') WHERE user=?",
                    (new_bonus, kid))
                write_state_file(kid, "bonus", new_bonus, new_bonus)
                log("[BONUS] " + kid + ": " + str(bonus) + " -> " + str(new_bonus) + " min")
                if new_bonus == 0:
                    # Bonus zerou: avalia se pode continuar no modo regular
                    within = is_in_scheduled_hours(kid, cfg)
                    if within and regular_remaining > 0:
                        log("[BONUS->REGULAR] " + kid + ": transitando para regular (" + str(regular_remaining) + " min restantes)")
                        write_state_file(kid, "regular", regular_remaining, 0)
                    else:
                        reason = "Bonus esgotado"
                        if not within:
                            reason += " e fora do horario permitido (horario=" + horario_cfg + ", agora=" + now_str + ")"
                        if regular_remaining <= 0:
                            reason += " e tempo regular esgotado"
                        write_state_file(kid, "esgotado", 0, 0)
                        force_logout(kid, reason)
            else:
                # Sem bonus: valida horario e tempo regular
                within = is_in_scheduled_hours(kid, cfg)
                if within and regular_remaining > 0:
                    new_used = regular_used + 1
                    conn.execute(
                        "UPDATE bonus_pool SET regular_used_today=?, last_updated=datetime('now','localtime') WHERE user=?",
                        (new_used, kid))
                    new_remaining = max(0, limit_min - new_used)
                    write_state_file(kid, "regular", new_remaining, 0)
                    log("[REGULAR] " + kid + ": " + str(regular_used) + "/" + str(limit_min) + " -> " + str(new_used) + "/" + str(limit_min))
                else:
                    if not within and regular_remaining <= 0:
                        reason = ("Fora do horario e tempo regular esgotado"
                                  + " (horario=" + horario_cfg + ", agora=" + now_str + ")")
                    elif not within:
                        reason = ("Fora do horario permitido"
                                  + " (horario=" + horario_cfg + ", agora=" + now_str + ")")
                    else:
                        reason = ("Tempo regular esgotado"
                                  + " (" + str(regular_used) + "/" + str(limit_min) + " min)")
                    write_state_file(kid, "esgotado", 0, 0)
                    force_logout(kid, reason)


if __name__ == "__main__":
    main()
