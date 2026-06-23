#!/bin/bash
# Reseta bonus pool e restaura horarios a meia-noite
python3 << 'PYEOF'
import json, subprocess, sqlite3
from pathlib import Path
SAVED = Path("/var/lib/kid-dashboard/saved-hours.json")
DB = Path("/var/lib/kid-dashboard/credits.db")
if SAVED.exists():
    try:
        saved = json.loads(SAVED.read_text())
        for user, hpd in list(saved.items()):
            for day, hours in hpd.items():
                subprocess.run(["timekpra", "--setallowedhours", user, day, hours],
                               capture_output=True)
            del saved[user]
            print("Restaurado:", user)
        SAVED.write_text(json.dumps(saved, indent=2))
    except Exception as e: print("Erro restore:", e)
if DB.exists():
    try:
        with sqlite3.connect(str(DB)) as conn:
            conn.execute("UPDATE bonus_pool SET minutes_remaining=0, last_updated=datetime('now','localtime')")
            print("Bonus pool zerado")
    except Exception as e: print("Erro reset bonus:", e)
PYEOF
