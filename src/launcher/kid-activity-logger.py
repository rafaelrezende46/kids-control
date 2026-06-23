#!/usr/bin/env python3
"""Logger leve de atividade — captura janela ativa a cada 30s."""
import subprocess, os, time, sys
from pathlib import Path
from datetime import datetime

user = os.environ.get("USER", "unknown")
log_dir = Path.home() / ".kid-activity"
log_dir.mkdir(exist_ok=True)
log_file = log_dir / f"{datetime.now():%Y-%m-%d}.log"

while True:
    try:
        title = subprocess.run(
            ["xdotool", "getactivewindow", "getwindowname"],
            capture_output=True, text=True, timeout=2
        ).stdout.strip()
        cls = subprocess.run(
            ["xdotool", "getactivewindow", "getwindowclassname"],
            capture_output=True, text=True, timeout=2
        ).stdout.strip()
        with open(log_file, "a") as f:
            f.write(f"{datetime.now().isoformat()}\t{cls}\t{title}\n")
    except Exception as e:
        pass
    time.sleep(30)
