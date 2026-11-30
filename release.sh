#!/usr/bin/env bash
# Build + package a versioned release.
#   ./release.sh            rebuild the current VERSION
#   ./release.sh 0.9.1      bump to 0.9.1, then rebuild
# Output: <outdir>/zen-control-center-install-v<ver>.zip and zen-control-center-src-v<ver>.zip
# Versioning: MAJOR.MINOR.PATCH — PATCH for fixes, MINOR for new features,
# MAJOR when buyer-facing behavior changes incompatibly. 0.x = still being tested.
set -euo pipefail
cd "$(dirname "$0")"
OUT="${OUT:-/mnt/user-data/outputs}"
[ $# -ge 1 ] && echo "$1" > VERSION
VER="$(tr -d '[:space:]' < VERSION)"
[[ "$VER" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "bad version '$VER' (want X.Y.Z)"; exit 1; }
cp VERSION decky-plugin/VERSION
python3 - "$VER" <<'PY'
import json, sys, datetime
ver = sys.argv[1]
open("BUILD_INFO.json", "w").write(json.dumps({"version": ver, "build_date": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}))
import shutil; shutil.copy("BUILD_INFO.json", "decky-plugin/BUILD_INFO.json")
p = json.load(open("decky-plugin/package.json")); p["version"] = ver
json.dump(p, open("decky-plugin/package.json", "w"), indent=2)
PY
echo "== Decky plugin"
( cd decky-plugin && [ -d node_modules ] || npm install --no-audit --no-fund >/dev/null; npx tsc --noEmit && npx rollup -c >/dev/null )
echo "== App binary (node_modules kept out of the bundle)"
NM_PARK=""
if [ -d decky-plugin/node_modules ]; then NM_PARK="$(mktemp -d)"; mv decky-plugin/node_modules "$NM_PARK/"; fi
trap '[ -n "$NM_PARK" ] && mv "$NM_PARK/node_modules" decky-plugin/ 2>/dev/null || true' EXIT
pyinstaller --noconfirm build.spec >/tmp/zen-pyinstaller.log 2>&1 || { tail -20 /tmp/zen-pyinstaller.log; exit 1; }
echo "== Package"
W="$(mktemp -d)"; P="$W/zen-install-package"
mkdir -p "$P"/{dist,assets,scripts}
cp dist/zen-control-center "$P/dist/"
cp assets/zen-control-center.svg "$P/assets/"
cp scripts/install-desktop-entry*.sh scripts/launch-zen-control-center.sh scripts/zen-safeguard-notify.sh scripts/gpu-load-probe.sh "$P/scripts/"
[ -f INSTALL_README.md ] && cp INSTALL_README.md "$P/README.md"
echo "$VER" > "$P/VERSION"
S="$W/src/zen-control-center"; mkdir -p "$S"
tar --exclude=./dist --exclude=./build --exclude=__pycache__ --exclude=node_modules --exclude=./decky-plugin/dist -cf - . | tar -xf - -C "$S"
mkdir -p "$S/decky-plugin/dist"; cp -r decky-plugin/dist/. "$S/decky-plugin/dist/"
mkdir -p "$OUT"
rm -f "$OUT"/zen-control-center-install*.zip "$OUT"/zen-control-center-install*.sha256 "$OUT"/zen-control-center.zip "$OUT"/zen-control-center-src*.zip
( cd "$W" && zip -qr "$OUT/zen-control-center-install-v$VER.zip" zen-install-package )
( cd "$OUT" && sha256sum "zen-control-center-install-v$VER.zip" > "zen-control-center-install-v$VER.zip.sha256" )
( cd "$W/src" && zip -qr "$OUT/zen-control-center-src-v$VER.zip" zen-control-center )
ls -la "$OUT"/*v"$VER".zip
echo "Built v$VER"
