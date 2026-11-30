#!/usr/bin/env bash
# GPU load probe for the BC-250. Finds out which GPU-load sources actually work
# on THIS board/kernel so zen Control Center can use a real one.
# Run it TWICE with sudo: once with the system idle, once while a game or
# benchmark is running:
#     sudo bash gpu-load-probe.sh idle
#     sudo bash gpu-load-probe.sh load
# Each run writes ~/zen-gpu-probe-<label>.txt (and prints it). Send both files.
LABEL="${1:-run}"
HOME_DIR="$(getent passwd "${SUDO_USER:-$USER}" | cut -d: -f6)"
OUT="$HOME_DIR/zen-gpu-probe-$LABEL.txt"
exec > >(tee "$OUT") 2>&1

echo "== zen GPU load probe: $LABEL   $(date)"
echo "kernel: $(uname -r)"
CARD=""
for c in card1 card0; do [ -e /sys/class/drm/$c/device/gpu_busy_percent ] && { CARD=$c; break; }; done
echo "card: ${CARD:-none found}"
DEV=/sys/class/drm/$CARD/device

echo
echo "== 1. gpu_busy_percent (what MangoHud/most tools read), 8 samples"
for i in 1 2 3 4 5 6 7 8; do printf "%s " "$(cat $DEV/gpu_busy_percent 2>&1)"; sleep 0.25; done; echo

echo
echo "== 2. current clocks / governor"
grep '\*' $DEV/pp_dpm_sclk 2>&1
systemctl is-active cyan-skillfish-governor-smu 2>&1
grep -n "fix-metrics\|fix-freq" /etc/cyan-skillfish-governor-smu/config.toml 2>&1

echo
echo "== 3. gpu_metrics raw header + activity fields"
python3 - "$DEV/gpu_metrics" <<'PY'
import struct, sys
try:
    d = open(sys.argv[1], "rb").read()
except Exception as e:
    print("cannot read gpu_metrics:", e); sys.exit()
size, fmt, cont = struct.unpack_from("<HBB", d, 0)
print(f"bytes={len(d)} structure_size={size} format_revision={fmt} content_revision={cont}")
print("first 48 bytes as u16:", struct.unpack_from("<24H", d, 0) if len(d) >= 48 else "short")
if fmt == 2 and len(d) >= 32:
    print("v2.x average_gfx_activity (u16 @28):", struct.unpack_from("<H", d, 28)[0])
    print("v2.x average_mm_activity  (u16 @30):", struct.unpack_from("<H", d, 30)[0])
PY

echo
echo "== 4. umr (reads the real GPU 'busy' register, root only)"
if command -v umr >/dev/null; then
  umr --version 2>&1 | head -1
  for i in 1 2 3; do
    timeout 20 umr -O bits -r '*.*.GRBM_STATUS' 2>&1 | head -40
    echo "--"
  done
else
  echo "umr not installed"
fi

echo
echo "== 5. debugfs register file"
ls -la /sys/kernel/debug/dri/*/amdgpu_regs* 2>&1 | head

echo
echo "== 6. radeontop (if installed): 3 one-second samples"
if command -v radeontop >/dev/null; then
  timeout 10 radeontop -d - -l 3 -i 1 2>&1 | tail -4
else
  echo "radeontop not installed"
fi
echo
echo "== done — saved to $OUT"
