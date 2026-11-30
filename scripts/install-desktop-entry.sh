#!/bin/bash
# Run this ONCE after unzipping the project, from inside the project
# directory: scripts/install-desktop-entry.sh
#
# Generates zen-control-center.desktop with the correct absolute paths for
# THIS machine (a static .desktop file shipped in the zip can't work — the
# project could be unzipped anywhere) and installs it to the user's own
# app menu. No root needed — everything here is user-level (~/.local).
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LAUNCHER="$DIR/scripts/launch-zen-control-center.sh"
ICON="$DIR/assets/zen-control-center.svg"
APPS_DIR="$HOME/.local/share/applications"
DESKTOP_FILE="$APPS_DIR/zen-control-center.desktop"

chmod +x "$LAUNCHER"
mkdir -p "$APPS_DIR"

cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=zen Control Center
Comment=CU/CPU/GPU/fan control for the BC-250-based zen gaming PC
Exec="$LAUNCHER"
Icon=$ICON
Terminal=false
Categories=System;Settings;
EOF

chmod +x "$DESKTOP_FILE"

# Login-time notification after an automatic rollback.
NOTIFY="$DIR/scripts/zen-safeguard-notify.sh"
if [ -f "$NOTIFY" ]; then
    chmod +x "$NOTIFY"
    mkdir -p "$HOME/.config/autostart"
    cat > "$HOME/.config/autostart/zen-safeguard-notify.desktop" <<EOF2
[Desktop Entry]
Type=Application
Name=zen safeguard notice
Exec="$NOTIFY"
NoDisplay=true
EOF2
fi

echo "Installed: $DESKTOP_FILE"
echo "It should now appear in your application menu as 'zen Control Center'."
echo "If it doesn't show up immediately, log out/in, or run:"
echo "  update-desktop-database ~/.local/share/applications 2>/dev/null || true"
