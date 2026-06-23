# kid-control

Sistema de controle parental para Linux, desenvolvido para uso em lan house doméstica. Permite gerenciar o tempo de uso, bônus, apps e sites das crianças por meio de um painel web.

---

## Funcionalidades

- **Painel web** (Flask, porta 5000) — gerenciamento completo em tempo real
- **Launcher fullscreen** (GTK3) — substitui o desktop, as crianças só veem o que você liberar
- **Sistema de bônus soberano** — bônus ignora horário e limite diário; ao esgotar, avalia regularmente
- **Limites diários e horários** — integração com Timekpr-nExT para enforcement no nível do PAM
- **Limite semanal de apps** — conta dias distintos de uso por semana, bloqueia ao atingir o limite
- **Blocklist de sites** — editar no painel aplica imediatamente via `/etc/hosts` + flush do cache DNS
- **Log detalhado** — watcher registra login/logout/bônus/regular/motivo do logout forçado

---

## Arquitetura

```
/opt/kid-dashboard/
  server.py                  # Dashboard Flask (roda como root via systemd)

/usr/local/bin/
  kid-launcher               # Launcher GTK3 fullscreen
  kid-session-wrapper.sh     # Wrapper do Openbox: cursor, screensaver, inicia launcher
  kid-bonus-watcher.py       # Watcher (cron 1x/min): consome bônus/regular, força logout
  kid-sync-timekpr.py        # Propaga kid-config.json para o Timekpr-nExT
  kid-restore-hours.sh       # Restaura horários após reset noturno
  kid-activity-logger.py     # Loga janela ativa a cada 30s (por usuário)

/var/lib/kid-dashboard/
  kid-config.json            # Fonte da verdade: horários, limites, usuários
  credits.db                 # SQLite: bônus, uso diário, uso semanal, créditos
  public/state-<user>.json   # Estado atual de cada usuário (modo, minutos restantes)

/etc/kid-launcher/
  configs/<user>.json        # Configuração individual do launcher por usuário
  icons/                     # Ícones PNG dos atalhos de sites
  photos/                    # Fotos de perfil das crianças
  backgrounds/               # Papéis de parede

/etc/systemd/system/
  kid-dashboard.service      # Serviço do painel web

/etc/cron.d/
  kid-bonus-watcher          # Executa o watcher todo minuto como root
```

---

## Requisitos

- Linux Mint 22 / Ubuntu 24.04
- Python 3 + Flask (`pip3 install flask`)
- [Timekpr-nExT](https://launchpad.net/timekpr-next) instalado e configurado
- Google Chrome
- Openbox
- GTK3 + PyGObject (`python3-gi`)

---

## Instalação

```bash
git clone https://github.com/seu-usuario/kid-control.git
cd kid-control
sudo bash install/install.sh
```

Após instalar:

1. Crie um usuário Linux para cada criança: `sudo adduser <nome>`
2. Edite `/var/lib/kid-dashboard/kid-config.json` com horários e limites
3. Crie `/etc/kid-launcher/configs/<user>.json` para cada criança (veja exemplo em `config/example/`)
4. Configure o Timekpr-nExT para cada usuário via `sudo timekpra --help`
5. Configure o display manager (LightDM/GDM) para usar `kid-session-wrapper.sh` como sessão das crianças

---

## Estrutura do kid-config.json

```json
{
  "victor": {
    "hours": {
      "1": "18;19;20;21",
      "2": "18;19;20;21"
    },
    "daily_limits_seconds": [3600, 3600, 3600, 3600, 3600, 3600, 3600]
  }
}
```

Dias: 1=Segunda ... 7=Domingo. Horas separadas por `;`.

---

## Estrutura do config do launcher (`/etc/kid-launcher/configs/<user>.json`)

```json
{
  "display_name": "Victor",
  "greeting_emoji": "🦖",
  "primary_color": "#4A90E2",
  "apps": [
    { "name": "GCompris", "desktop_file": "org.kde.gcompris", "comment": "Vários jogos" }
  ],
  "shortcuts": [
    {
      "name": "Iguinho",
      "exec": "google-chrome --app=https://www.iguinho.com.br/jogos.html --user-data-dir=/home/victor/.config/chrome-victor",
      "icon": "/etc/kid-launcher/icons/iguinho.png",
      "comment": "Jogos infantis BR"
    }
  ],
  "weekly_limit_enabled": true,
  "weekly_limit_days": 3
}
```

---

## Sistema de bônus

- Bônus é concedido pelo painel (em minutos)
- Enquanto `bonus > 0`: consume 1 min/tick, **ignora horário e limite diário**
- Quando bônus zera: avalia no mesmo tick se pode continuar em modo regular
- Ao final do dia: bônus expira automaticamente

---

## Logs

```bash
# Watcher (bônus, logout, status)
tail -f /var/log/kid-bonus-watcher.log

# Dashboard
journalctl -u kid-dashboard -f

# Sync do Timekpr
tail -f /var/log/kid-sync-timekpr.log
```

---

## Licença

MIT — Desenvolvido por [RealDev](https://github.com/realdev)
