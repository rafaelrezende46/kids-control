#!/usr/bin/env python3
"""Sincroniza Timekpr a partir do kid-config.json (fonte da verdade)."""
import json, subprocess, re, sys
from pathlib import Path
from datetime import datetime

CONFIG = Path("/var/lib/kid-dashboard/kid-config.json")
LOG = Path("/var/log/kid-sync-timekpr.log")

def log(msg):
    line = datetime.now().isoformat() + " " + msg
    print(line)
    try:
        with open(LOG, "a") as f:
            f.write(line + "\n")
    except Exception:
        pass

def norm_hours(hstr):
    """18[0-29] -> 18[00-29] (timekpr quer 2 digitos nos minutos)."""
    def pad(m):
        return "[" + m.group(1).zfill(2) + "-" + m.group(2).zfill(2) + "]"
    return re.sub(r"\[(\d+)-(\d+)\]", pad, hstr)

def run(args):
    try:
        r = subprocess.run(["timekpra"] + args, capture_output=True, text=True, timeout=10)
        if r.returncode != 0:
            log("  ERRO: timekpra " + " ".join(args) + " -> " + (r.stderr or r.stdout).strip()[:150])
            return False
        return True
    except Exception as e:
        log("  EXCEPT: " + str(e))
        return False

def main():
    if not CONFIG.exists():
        log("[ERRO] kid-config.json nao existe")
        sys.exit(1)

    cfg = json.loads(CONFIG.read_text())
    log("=== sync iniciado (" + str(len(cfg)) + " usuarios) ===")

    for user, ucfg in cfg.items():
        # dias permitidos
        run(["--setalloweddays", user, "1;2;3;4;5;6;7"])
        # horas por dia
        hours = ucfg.get("hours", {})
        for day in ["1","2","3","4","5","6","7"]:
            hstr = hours.get(day, "")
            if hstr:
                run(["--setallowedhours", user, day, norm_hours(hstr)])
        # limites diarios
        ds = ucfg.get("daily_limits_seconds", [3600]*7)
        run(["--settimelimits", user, ";".join(str(int(s)) for s in ds[:7])])
        # limite semanal
        wl = ucfg.get("weekly_limit_seconds")
        if wl:
            run(["--settimelimitweek", user, str(int(wl))])
        log("  sincronizado: " + user)

    log("=== sync concluido ===")

if __name__ == "__main__":
    main()
