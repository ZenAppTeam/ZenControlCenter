#!/bin/bash
# Run ONCE per board during bring-up, before the buyer's own account ever
# exists — needs root (matches every other per-board install step:
# governor, CU manager, etc.). Installs system-wide so the app menu entry
# and launcher work for WHATEVER username the buyer creates on their own
# first boot, not just whichever account we happened to run this as.
#
# Real gap this replaces: the other install script
# (install-desktop-entry.sh) writes to $HOME/.local/share/applications —
# correct for a buyer installing it themselves post-purchase, but wrong
# for pre-shipping, since that path is invisible to any account created
# after the one that ran it. Same class of bug already learned the hard
# way for the CU manager and 8-core unlock tools (see build-pipeline
# notes: "all system paths must be user-agnostic").
set -e

if [ "$EUID" -ne 0 ]; then
    echo "Needs root — run with sudo." >&2
    exit 1
fi

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BIN_SRC="$DIR/dist/zen-control-center"
ICON_SRC="$DIR/assets/zen-control-center.svg"

if [ ! -x "$BIN_SRC" ]; then
    echo "No built binary at $BIN_SRC — build it first (pyinstaller build.spec)." >&2
    exit 1
fi

INSTALL_DIR="/usr/local/share/zen-tools/zen-control-center"
BIN_DEST="$INSTALL_DIR/zen-control-center"
ICON_DEST="$INSTALL_DIR/zen-control-center.svg"
DESKTOP_FILE="/usr/local/share/applications/zen-control-center.desktop"

mkdir -p "$INSTALL_DIR"
# Stop any running copy, then replace the binary by writing a new file and
# renaming it over the old one. A plain overwrite fails with "Text file busy"
# while the app is running; a rename always works.
pkill -f '^/usr/local/share/zen-tools/zen-control-center/zen-control-center' 2>/dev/null || true
pkill -x zen-control-cen 2>/dev/null || true
sleep 1
install -m 0755 "$BIN_SRC" "$BIN_DEST.new"
mv -f "$BIN_DEST.new" "$BIN_DEST"
install -m 0644 "$ICON_SRC" "$ICON_DEST"

mkdir -p "$(dirname "$DESKTOP_FILE")"
cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=zen Control Center
Comment=CU/CPU/GPU/fan control for the BC-250-based zen gaming PC
Exec="$BIN_DEST"
Icon=$ICON_DEST
Terminal=false
Categories=System;Settings;
EOF
chmod 0644 "$DESKTOP_FILE"

# Login-time notification after an automatic rollback.
NOTIFY_SRC="$(cd "$(dirname "$0")" && pwd)/zen-safeguard-notify.sh"
if [ -f "$NOTIFY_SRC" ]; then
    install -m 0755 "$NOTIFY_SRC" /usr/local/share/zen-tools/zen-safeguard-notify.sh
    mkdir -p /etc/xdg/autostart
    cat > /etc/xdg/autostart/zen-safeguard-notify.desktop <<EOF2
[Desktop Entry]
Type=Application
Name=zen safeguard notice
Exec=/usr/local/share/zen-tools/zen-safeguard-notify.sh
NoDisplay=true
X-GNOME-Autostart-enabled=true
EOF2
fi

update-desktop-database /usr/local/share/applications 2>/dev/null || true

echo "Installed system-wide: $BIN_DEST"
echo "Installed version: $(cat "$DIR/VERSION" 2>/dev/null || echo unknown)  (binary sha256 ${BIN_DEST_SHA:-$(sha256sum "$BIN_DEST" | cut -c1-12)})"
echo "Desktop entry: $DESKTOP_FILE"
echo "Will appear in the app menu for any user account, including ones created later."
