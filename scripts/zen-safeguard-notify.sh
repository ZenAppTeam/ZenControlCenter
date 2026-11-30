#!/usr/bin/env bash
# Desktop notification after an automatic GPU-settings rollback.
# Runs at login (XDG autostart). Shows each rollback once.
F=/var/lib/zen-safeguard/rolled_back
[ -s "$F" ] || exit 0
line=$(head -n1 "$F")
when=${line%%|*}
msg=${line#*|}
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/zen-control-center"
mkdir -p "$STATE"
[ "$(cat "$STATE/last-rollback-notified" 2>/dev/null)" = "$when" ] && exit 0
sleep 8   # let the desktop notification daemon come up
if command -v notify-send >/dev/null 2>&1; then
    notify-send -u critical -i dialog-warning "zen: GPU settings rolled back" \
        "$msg. The unit is running its last known-good settings. Open zen Control Center for details."
fi
printf '%s' "$when" > "$STATE/last-rollback-notified"
