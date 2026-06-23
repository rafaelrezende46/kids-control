#!/bin/bash
LOG=/tmp/cursor-debug-$USER.log
echo "=== $(date) - $USER ===" >> $LOG

# Le tamanho do arquivo simples (por usuario)
PREF_FILE="$HOME/.kid-launcher/cursor.txt"
if [ -f "$PREF_FILE" ]; then
    SIZE=$(cat "$PREF_FILE" 2>/dev/null | tr -d '[:space:]')
fi
[ -z "$SIZE" ] && SIZE=48

# Theme: usa Bibata-Modern-Classic (cursor preto bonito) por padrao
THEME="Bibata-Modern-Classic"

echo "Theme=$THEME Size=$SIZE" >> $LOG

# Exporta env vars
export XCURSOR_THEME="$THEME"
export XCURSOR_SIZE="$SIZE"

# Aplica via xrdb
echo "Xcursor.theme: $THEME" | xrdb -merge
echo "Xcursor.size: $SIZE" | xrdb -merge

# Inicia openbox (vai herdar XCURSOR_*)
openbox &
sleep 1

# Daemon de configs XFCE
xfsettingsd &
sleep 1

# Sincroniza xfconf com nossas configs (caso o usuario abra xfce4-mouse-settings)
xfconf-query -c xsettings -p /Gtk/CursorThemeName -s "$THEME" 2>/dev/null
xfconf-query -c xsettings -p /Gtk/CursorThemeSize -s "$SIZE" 2>/dev/null

# Reseta cursor da raiz
xsetroot -cursor_name left_ptr

# Anti-screensaver
xset s off
xset -dpms
xset s noblank

exec /usr/local/bin/kid-launcher
