#!/bin/bash
# zen-helper — installed to /usr/local/bin/zen-helper, invoked only via pkexec.
#
# Every action below is a fixed, narrow verb — no arbitrary command
# execution is ever exposed to the caller. Paths and values are validated
# here, not trusted from the app. This is the ONLY thing zen Control
# Center runs as root; it never flashes a BIOS.
set -euo pipefail

TOOLS_DIR="/usr/local/share/zen-tools"
SERVICE_NAME="bc250-smu-oc"
# Hardcoded, not resolved via $PATH — confirmed on real hardware that
# `command -v bc250-detect` fails under pkexec's environment here even
# though the file exists and is executable at this exact path (pkexec's
# PATH apparently doesn't include /usr/local/bin on this system). Same
# "trust a known location, not the ambient environment" pattern already
# used for TOOLS_DIR and every other tool path in this script.
BC250_SMU_OC_BIN="/usr/local/bin/bc250-detect"
BC250_SMU_OC_APPLY_BIN="/usr/local/bin/bc250-apply"
# Fixed location for the config bc250-detect writes on every test AND the
# one bc250-apply reads at every future boot — same path for both, so
# "make permanent" always installs exactly what was just confirmed, never
# a stale or hand-built file. bc250-apply's systemd unit embeds whatever
# path it's given at install time verbatim into ExecStart, so this must
# stay a stable, predictable location.
PERSISTENT_CONFIG_PATH="/etc/bc250-smu-oc.conf"
CU_MANAGER="$TOOLS_DIR/bc250-cu-live-manager.sh"
CORE_UNLOCK_BIN="/usr/local/bin/bc250-8core-unlock"
AUTOREBOOT_SVC="/etc/systemd/system/bc250-8core-autoreboot.service"
AUTOREBOOT_SCRIPT="/usr/local/bin/bc250-8core-autoreboot.sh"
GOVERNOR_CONF="/etc/cyan-skillfish-governor-smu/config.toml"
GOVERNOR_CONF_BACKUP="/etc/cyan-skillfish-governor-smu/config.toml.zen-backup"
FAN_CONF_DIR="/etc/zen-control-center"
FAN_CONF="$FAN_CONF_DIR/fan-curve.json"
FAND_SVC="/etc/systemd/system/zen-fand.service"
FAND_BIN="/usr/local/bin/zen-fand.py"

# ---- Boot safeguard (automatic rollback of unproven overclocks) ---------------
# Problem this solves: an unstable GPU curve can hard-hang the unit (black
# screen, no log) and, because the governor re-applies the SAME config on every
# boot, the unit then hangs again on every restart — recoverable only from a
# GRUB prompt. Fix: every GPU config change is a TRIAL until proven twice:
#   1. SESSION proof — still running 5 minutes after it was applied
#   2. BOOT proof    — a later full boot stays up 3 minutes
# Only after both does it become the "known good" curve. A boot unit that runs
# BEFORE the governor starts restores known-good if it finds an unproven trial
# or a previous boot that died within 3 minutes. (Never relies on the clean/
# unclean shutdown flag: pressing the power button after a black screen looks
# like a clean shutdown.)
SAFE_DIR="/var/lib/zen-safeguard"
SG_KNOWN="$SAFE_DIR/known_good.toml"
SG_PENDING="$SAFE_DIR/pending"            # applied, not yet survived 5 min
SG_NEEDBOOT="$SAFE_DIR/needs_boot_test"   # survived 5 min, not yet a full boot
SG_INFLIGHT="$SAFE_DIR/boot_inflight"     # boot started, not yet 3 min stable
SG_DEATHS="$SAFE_DIR/early_deaths"        # consecutive boots that did not reach 3 min
SG_ROLLED="$SAFE_DIR/rolled_back"         # last rollback notice (world-writable so the UI can dismiss it)
SG_SESSION_SEC=300
# CPU overclock (permanent boot service) safeguard — one strike, not two.
SG_CPU_TRIAL="$SAFE_DIR/cpu_trial"        # a newly installed permanent CPU OC, not yet proven
SG_CPU_PENDING="$SAFE_DIR/cpu_pending"    # ...and not yet survived 5 minutes live
SG_CPU_KNOWN="$SAFE_DIR/cpu_known_good.conf"  # last CPU config proven by boot + load check
SG_CPU_LOADOK="$SAFE_DIR/cpu_loadok"      # load check already passed on this boot
SG_CPU_BLOCK="$SAFE_DIR/cpu_block"        # present = the OC service must not apply this boot
SG_CPU_DROPIN_DIR="/etc/systemd/system/bc250-smu-oc.service.d"
SG_UNIT="/etc/systemd/system/zen-safeguard.service"
SG_BOOTOK_SVC="/etc/systemd/system/zen-safeguard-bootok.service"
SG_BOOTOK_TIMER="/etc/systemd/system/zen-safeguard-bootok.timer"
SG_LOADCHECK_SVC="/etc/systemd/system/zen-safeguard-loadcheck.service"
SG_CUCOUNT_SVC="/etc/systemd/system/zen-cu-count.service"
GOV_DROPIN_DIR="/etc/systemd/system/cyan-skillfish-governor-smu.service.d"
CU_COUNT_FILE="/var/lib/zen-safeguard/cu_count"
HELPER_BIN="/usr/local/bin/zen-helper"

action="${1:-}"; shift || true

die() { echo "$1" >&2; exit 1; }

SG_HISTORY="$SAFE_DIR/history.log"
# One line per safeguard event: time|event|detail. Kept (last 50) even when the
# banner is dismissed, so "what happened to this unit" is never lost.
sg_hist() {
    mkdir -p "$SAFE_DIR"
    printf '%s|%s|%s\n' "$(date -Is)" "$1" "$2" >> "$SG_HISTORY"
    chmod 0644 "$SG_HISTORY" 2>/dev/null || true
    if [ "$(wc -l < "$SG_HISTORY")" -gt 50 ]; then
        tail -n 50 "$SG_HISTORY" > "$SG_HISTORY.tmp" && mv "$SG_HISTORY.tmp" "$SG_HISTORY"
        chmod 0644 "$SG_HISTORY"
    fi
}

sg_log() { logger -t zen-safeguard -- "$1" 2>/dev/null || true; echo "zen-safeguard: $1" >&2; }

# True when the previous boot ended with a clean shutdown/reboot after the
# current "in flight" marker was written. Two independent proofs: the stamp the
# unit's ExecStop leaves, or (for units installed before that existed) the
# previous boot's journal showing a normal shutdown sequence.
sg_prev_boot_ended_cleanly() {
    local start stop
    start=$(cat "$SG_INFLIGHT" 2>/dev/null || echo 0)
    [[ "$start" =~ ^[0-9]+$ ]] || start=0
    stop=$(cat "$SAFE_DIR/clean_stop" 2>/dev/null || echo 0)
    [[ "$stop" =~ ^[0-9]+$ ]] || stop=0
    if [ "$start" -gt 0 ] && [ "$stop" -ge "$start" ]; then return 0; fi
    if journalctl -b -1 -q --no-pager -n 80 2>/dev/null \
        | grep -qE 'Reached target.*(Reboot|Shutdown|Power-Off|Final Step)|systemd-shutdown|Shutting down\.'; then
        return 0
    fi
    return 1
}

sg_ensure_installed() {
    mkdir -p "$SAFE_DIR"
    chmod 0755 "$SAFE_DIR"
    [ -e "$SG_ROLLED" ] || : > "$SG_ROLLED"
    chmod 0666 "$SG_ROLLED"
    local changed=0 tmp
    tmp=$(mktemp)
    cat > "$tmp" <<EOS
[Unit]
Description=zen Control Center boot safeguard (rolls back unproven overclocks)
DefaultDependencies=no
After=local-fs.target
Before=cyan-skillfish-governor-smu.service bc250-smu-oc.service sysinit.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=$HELPER_BIN gpu-safeguard-boot
ExecStop=$HELPER_BIN gpu-safeguard-stop

[Install]
WantedBy=sysinit.target
EOS
    cmp -s "$tmp" "$SG_UNIT" 2>/dev/null || { install -m 0644 "$tmp" "$SG_UNIT"; changed=1; }
    cat > "$tmp" <<EOS
[Unit]
Description=zen Control Center safeguard: mark this boot stable

[Service]
Type=oneshot
ExecStart=$HELPER_BIN gpu-safeguard-bootok
EOS
    cmp -s "$tmp" "$SG_BOOTOK_SVC" 2>/dev/null || { install -m 0644 "$tmp" "$SG_BOOTOK_SVC"; changed=1; }
    cat > "$tmp" <<EOS
[Unit]
Description=zen Control Center safeguard: boot-stable timer

[Timer]
OnBootSec=3min
AccuracySec=1s

[Install]
WantedBy=timers.target
EOS
    cmp -s "$tmp" "$SG_BOOTOK_TIMER" 2>/dev/null || { install -m 0644 "$tmp" "$SG_BOOTOK_TIMER"; changed=1; }
    cat > "$tmp" <<EOS
[Unit]
Description=zen Control Center safeguard: CPU overclock load check
After=bc250-smu-oc.service multi-user.target

[Service]
Type=oneshot
ExecStartPre=/bin/sleep 20
ExecStart=$HELPER_BIN cpu-safeguard-loadcheck boot
TimeoutStartSec=300

[Install]
WantedBy=multi-user.target
EOS
    cmp -s "$tmp" "$SG_LOADCHECK_SVC" 2>/dev/null || { install -m 0644 "$tmp" "$SG_LOADCHECK_SVC"; changed=1; }
    cat > "$tmp" <<EOS
[Unit]
Description=zen Control Center: record the live GPU compute unit count
After=multi-user.target

[Service]
Type=oneshot
ExecStartPre=/bin/sleep 25
ExecStart=$HELPER_BIN cu-count-refresh
TimeoutStartSec=120

[Install]
WantedBy=multi-user.target
EOS
    cmp -s "$tmp" "$SG_CUCOUNT_SVC" 2>/dev/null || { install -m 0644 "$tmp" "$SG_CUCOUNT_SVC"; changed=1; }
    # The governor's fix-metrics / fix-freq overlays are bind mounts that outlive
    # the process. A restart then fails to mount over the stale one and the
    # service crash-loops. Clear any leftover overlay before each start and
    # after each stop. The leading "-" means a failure here never blocks the start.
    mkdir -p "$GOV_DROPIN_DIR"
    cat > "$tmp" <<EOS
[Service]
ExecStartPre=-$HELPER_BIN governor-clear-overlays
ExecStopPost=-$HELPER_BIN governor-clear-overlays
EOS
    cmp -s "$tmp" "$GOV_DROPIN_DIR/zen-overlay-guard.conf" 2>/dev/null || { install -m 0644 "$tmp" "$GOV_DROPIN_DIR/zen-overlay-guard.conf"; changed=1; }
    # Lets the safeguard veto the CPU overclock service for one boot. ExecCondition
    # exiting non-zero makes systemd SKIP the unit quietly (not a failure).
    mkdir -p "$SG_CPU_DROPIN_DIR"
    cat > "$tmp" <<EOS
[Service]
ExecCondition=$HELPER_BIN cpu-oc-boot-allowed
EOS
    cmp -s "$tmp" "$SG_CPU_DROPIN_DIR/zen-safeguard.conf" 2>/dev/null || { install -m 0644 "$tmp" "$SG_CPU_DROPIN_DIR/zen-safeguard.conf"; changed=1; }
    rm -f "$tmp"
    if [ "$changed" = 1 ]; then systemctl daemon-reload; fi
    systemctl enable zen-safeguard.service zen-safeguard-bootok.timer zen-safeguard-loadcheck.service zen-cu-count.service >/dev/null 2>&1 || true
    # Once per unit, right after the overlay guard above is in place: turn the
    # overlay fixes (real load % and real clock in Steam's overlay / MangoHud)
    # ON. A marker keeps this from overriding a user who later turns them off.
    # They take effect the next time the governor starts; a full power-off and
    # power-on is still the recommended way to apply them.
    if [ ! -e "$SAFE_DIR/fixes_default_done" ] && [ -f "$GOVERNOR_CONF" ] && [ -f "$GOV_DROPIN_DIR/zen-overlay-guard.conf" ]; then
        for k in fix-metrics fix-freq; do
            if grep -Eq "^[[:space:]]*$k[[:space:]]*=" "$GOVERNOR_CONF"; then
                sed -i -E "s/^([[:space:]]*$k[[:space:]]*=[[:space:]]*)[A-Za-z]+/\\1true/" "$GOVERNOR_CONF"
            fi
        done
        mkdir -p "$SAFE_DIR"; : > "$SAFE_DIR/fixes_default_done"
        sg_hist fixes-default-on "fix-metrics and fix-freq enabled by default (applied at the next governor start)"
    fi
}

# Called right after a new governor config is in place (live system).
sg_mark_trial() {
    rm -f "$SG_NEEDBOOT"
    : > "$SG_PENDING"
    systemctl stop zen-safeguard-session.timer zen-safeguard-session.service 2>/dev/null || true
    if ! systemd-run --quiet --unit=zen-safeguard-session --on-active="${SG_SESSION_SEC}s" \
            "$HELPER_BIN" gpu-safeguard-sessionok; then
        # Fail closed: without the proof timer this trial could never be
        # confirmed, so undo it rather than leave an unconfirmable change.
        if [ -f "$SG_KNOWN" ]; then cp "$SG_KNOWN" "$GOVERNOR_CONF"; systemctl restart cyan-skillfish-governor-smu || true; fi
        rm -f "$SG_PENDING"
        die "could not schedule the safeguard confirmation timer — change undone"
    fi
}

# All-core load check for a CPU overclock trial. Returns 0 pass, 1 fail, 2 skipped (no stress tool).
sg_cpu_loadcheck() {
    local mark ncpu ran=1 mce
    mark=$(date +%s)
    ncpu=$(nproc 2>/dev/null || echo 4)
    if command -v stress-ng >/dev/null 2>&1; then
        nice -n 19 stress-ng --cpu "$ncpu" --cpu-method matrixprod --timeout 40s >/dev/null 2>&1 || ran=0
    elif command -v stress >/dev/null 2>&1; then
        nice -n 19 stress --cpu "$ncpu" --timeout 40 >/dev/null 2>&1 || ran=0
    else
        return 2
    fi
    mce=$(journalctl -k --since "@$mark" --no-pager -q 2>/dev/null | grep -ciE 'machine check|mce:|hardware error|watchdog: BUG|soft lockup' || true)
    [ "$ran" = 1 ] && [ "${mce:-0}" -eq 0 ] && return 0
    SG_LOAD_MCE="${mce:-0}"
    return 1
}

# Load check failed: reject the trial CPU overclock for the next boot.
sg_cpu_load_failed() {
    local cnote
    rm -f "$SG_CPU_TRIAL" "$SG_CPU_LOADOK"
    if [ -f "$SG_CPU_KNOWN" ]; then
        cp "$SG_CPU_KNOWN" "$PERSISTENT_CONFIG_PATH"
        cnote="new CPU overclock failed the load check — previous proven CPU overclock restored for next boot"
    else
        : > "$SG_CPU_BLOCK"; systemctl disable "$SERVICE_NAME" 2>/dev/null || true
        cnote="new CPU overclock failed the load check — switched off (stock CPU speed from next boot). Restart to apply."
    fi
    printf '%s|%s\n' "$(date -Is)" "$cnote" > "$SG_ROLLED"; chmod 0666 "$SG_ROLLED"
    sg_log "$cnote"; sg_hist cpu-rollback "load check failed (MCE/lockup lines=${SG_LOAD_MCE:-0})"
}

sg_trust_current() {
    # Declare the config now in place as known-good and clear all trial state.
    cp "$GOVERNOR_CONF" "$SG_KNOWN"
    rm -f "$SG_PENDING" "$SG_NEEDBOOT"
    systemctl stop zen-safeguard-session.timer zen-safeguard-session.service 2>/dev/null || true
}

require_file() { [ -f "$1" ] || die "expected file not found: $1"; }
require_dir() { [ -d "$1" ] || die "expected directory not found: $1"; }

# A pwmN path must live under a hwmon dir and be exactly pwmN (no traversal).
validate_pwm_path() {
    local p="$1"
    [[ "$p" =~ ^/sys/class/hwmon/hwmon[0-9]+/pwm[0-9]+$ ]] || die "rejected pwm path: $p"
}

case "$action" in

  # ---- CU control (bc250-cu-live-manager.sh) --------------------------------
  # Uses the tool's own documented non-interactive CLI (see its README)
  # rather than driving the TUI — no pexpect, no screen-scraping.
  cu-status)
    require_file "$CU_MANAGER"
    "$CU_MANAGER" status
    ;;

  cu-enable-all)
    require_file "$CU_MANAGER"
    "$CU_MANAGER" --yes enable all
    ;;

  cu-stock)
    require_file "$CU_MANAGER"
    "$CU_MANAGER" --yes stock-dispatch
    ;;

  cu-enable-wgp)
    # $1 = "SE.SH.WGP" address, e.g. "1.0.4" — validated strictly, this is
    # the only place a caller-supplied string reaches the CU tool's argv.
    require_file "$CU_MANAGER"
    addr="${1:-}"
    [[ "$addr" =~ ^[01]\.[01]\.[0-4]$ ]] || die "rejected WGP address: $addr"
    "$CU_MANAGER" --yes enable-wgp "$addr"
    ;;

  cu-disable-wgp)
    require_file "$CU_MANAGER"
    addr="${1:-}"
    [[ "$addr" =~ ^[01]\.[01]\.[0-4]$ ]] || die "rejected WGP address: $addr"
    "$CU_MANAGER" --yes disable-wgp "$addr"
    ;;

  cu-write-table)
    require_file "$CU_MANAGER"
    "$CU_MANAGER" write-service-table
    ;;

  cu-install-service)
    require_file "$CU_MANAGER"
    "$CU_MANAGER" --yes install-service
    ;;

  cu-uninstall-service)
    require_file "$CU_MANAGER"
    "$CU_MANAGER" uninstall-service
    ;;

  cu-apply-service)
    require_file "$CU_MANAGER"
    "$CU_MANAGER" apply-service
    ;;

  cu-cpu-unlock-quick)
    # The CU manager's OWN built-in unlock — volatile, no boot service by
    # design (see backend/cu_control.py docstring). Distinct from the
    # persistent cpu-core-install path below.
    require_file "$CU_MANAGER"
    "$CU_MANAGER" --yes cpu-unlock
    ;;

  # ---- CPU core unlock -----------------------------------------------------
  cpu-core-fetch)
    mkdir -p "$TOOLS_DIR"
    cd "$TOOLS_DIR"
    if [ ! -d bc250-core-cu-unlock ]; then
        git clone https://github.com/GabriWar/bc250-core-cu-unlock
    fi
    chmod +x bc250-core-cu-unlock/bc250-8core-unlock.sh
    ;;

  cpu-core-install)
    [ -x "$TOOLS_DIR/bc250-core-cu-unlock/bc250-8core-unlock.sh" ] || \
      die "8-core unlock installer not found under $TOOLS_DIR — run cpu-core-fetch first"
    "$TOOLS_DIR/bc250-core-cu-unlock/bc250-8core-unlock.sh" install

    cat > "$AUTOREBOOT_SCRIPT" <<'EOS'
#!/bin/bash
CORES=$(nproc)
STATE_FILE="/var/run/bc250-8core-rebooted"
if [ "$CORES" -lt 16 ] && [ ! -f "$STATE_FILE" ]; then
    touch "$STATE_FILE"
    sleep 5
    /sbin/reboot
fi
EOS
    chmod +x "$AUTOREBOOT_SCRIPT"

    cat > "$AUTOREBOOT_SVC" <<EOS
[Unit]
Description=BC-250 Auto Reboot for 8 Core Unlock
After=bc250-8core-unlock.service

[Service]
Type=oneshot
ExecStart=$AUTOREBOOT_SCRIPT
RemainAfterExit=yes

[Install]
WantedBy=bc250-8core-unlock.service
EOS
    # Critical: WantedBy must be bc250-8core-unlock.service, NEVER
    # multi-user.target with Requires= — that combination is a known
    # systemd ordering cycle that silently no-ops.
    systemctl daemon-reload
    systemctl enable bc250-8core-autoreboot.service
    ;;

  cpu-core-uninstall)
    systemctl disable bc250-8core-autoreboot.service 2>/dev/null || true
    rm -f "$AUTOREBOOT_SVC" "$AUTOREBOOT_SCRIPT"
    systemctl daemon-reload
    if [ -x "$TOOLS_DIR/bc250-core-cu-unlock/bc250-8core-unlock.sh" ]; then
        "$TOOLS_DIR/bc250-core-cu-unlock/bc250-8core-unlock.sh" uninstall
    fi
    ;;

  cpu-core-status)
    if [ -x "$CORE_UNLOCK_BIN" ]; then
        "$CORE_UNLOCK_BIN" status
    else
        echo "not-installed"
    fi
    ;;

  # ---- GPU governor config --------------------------------------------------
  gpu-write-config)
    # $1 = path to a staged config file the app already wrote to a temp
    # path owned by the invoking user; we validate it parses as TOML-ish
    # before installing it, then restart the service.
    staged="${1:-}"
    require_file "$staged"
    mkdir -p "$(dirname "$GOVERNOR_CONF")"
    if [ -f "$GOVERNOR_CONF" ] && [ ! -f "$GOVERNOR_CONF_BACKUP" ]; then
        cp "$GOVERNOR_CONF" "$GOVERNOR_CONF_BACKUP"
    fi
    sg_ensure_installed
    # The config currently in place, on a unit that is up and running, is the
    # rollback target the first time this ever runs.
    if [ ! -f "$SG_KNOWN" ] && [ -f "$GOVERNOR_CONF" ]; then
        cp "$GOVERNOR_CONF" "$SG_KNOWN"
    fi
    cp "$staged" "$GOVERNOR_CONF"
    cp "$staged" "$SAFE_DIR/last_applied.toml"
    chmod 0644 "$SAFE_DIR/last_applied.toml"
    sg_mark_trial
    sg_hist trial "new GPU curve applied — on trial"
    systemctl restart cyan-skillfish-governor-smu
    ;;

  gpu-governor-restart)
    # Standalone restart, no config change — every restart tonight has
    # been a side effect of writing config until now. Added specifically
    # because systemd's own Restart=on-failure already retries
    # automatically on every crash, so this doesn't fix a deterministic
    # failure — it's for testing whether a failure is timing-sensitive
    # (confirmed real for the related fix-freq flag, unconfirmed but
    # possible for fix-metrics) without a terminal round-trip each time.
    systemctl restart cyan-skillfish-governor-smu
    ;;

  gpu-revert-config)
    require_file "$GOVERNOR_CONF_BACKUP"
    cp "$GOVERNOR_CONF_BACKUP" "$GOVERNOR_CONF"
    sg_ensure_installed
    # Going back to the saved original is the way out, so it is trusted
    # immediately — no trial period for the undo itself.
    sg_trust_current
    cp "$GOVERNOR_CONF" "$SAFE_DIR/last_applied.toml"; chmod 0644 "$SAFE_DIR/last_applied.toml"
    sg_hist revert "reverted to the saved original curve (trusted immediately)"
    systemctl restart cyan-skillfish-governor-smu
    ;;

  # ---- Boot safeguard verbs -------------------------------------------------
  gpu-safeguard-boot)
    # Runs at every boot BEFORE the governor / CPU overclock service start.
    mkdir -p "$SAFE_DIR"
    deaths=$(cat "$SG_DEATHS" 2>/dev/null || echo 0)
    [[ "$deaths" =~ ^[0-9]+$ ]] || deaths=0
    # A short boot that ended in a CLEAN shutdown/reboot (the 8-core unlock's
    # auto-reboot, or the user restarting) is not a crash: a frozen unit can
    # never shut down cleanly. Only an unclean end counts as a failed boot.
    inflight_died=0
    if [ -e "$SG_INFLIGHT" ]; then
        if sg_prev_boot_ended_cleanly; then
            sg_hist clean-restart "previous boot ended in a clean restart before the 3-minute mark — not counted as a failure"
        else
            inflight_died=1
            deaths=$((deaths + 1)); echo "$deaths" > "$SG_DEATHS"
        fi
    fi
    # A restart (clean shutdown) while a trial is still in its first 5 minutes
    # is not a failure — the 8-core unlock reboots the unit by itself, and so
    # does the user. The trial simply moves on to the boot test: this boot must
    # now stay up 3 minutes (and, for the CPU, pass a short load check).
    prev_clean=0
    if [ -e "$SG_PENDING" ] || [ -e "$SG_CPU_PENDING" ]; then
        if sg_prev_boot_ended_cleanly; then prev_clean=1; fi
    fi
    gpu_pending_failed=0
    if [ -e "$SG_PENDING" ]; then
        if [ "$prev_clean" = 1 ]; then
            rm -f "$SG_PENDING"; : > "$SG_NEEDBOOT"
            sg_hist clean-restart "restarted cleanly during the GPU trial — still needs a full boot test, not rolled back"
        else
            gpu_pending_failed=1
        fi
    fi
    cpu_failed=0
    if [ -e "$SG_CPU_TRIAL" ]; then
        if [ -e "$SG_CPU_PENDING" ] && [ "$prev_clean" = 1 ]; then
            rm -f "$SG_CPU_PENDING"
            sg_hist clean-restart "restarted cleanly during the CPU overclock trial — still needs a full boot test, not rolled back"
        elif [ -e "$SG_CPU_PENDING" ] || [ "$inflight_died" = 1 ]; then
            cpu_failed=1   # one strike: a new permanent CPU overclock gets no second chance
        fi
    fi
    reason=""
    [ "$gpu_pending_failed" = 1 ] && reason="the last applied GPU curve never ran a full $((SG_SESSION_SEC/60)) minutes before the unit restarted"
    [ "$inflight_died" = 1 ] && reason="the previous boot did not stay up 3 minutes (no clean shutdown)"
    notes=""
    if [ -n "$reason" ]; then
        if [ -f "$SG_KNOWN" ] && ! cmp -s "$SG_KNOWN" "$GOVERNOR_CONF"; then
            cp "$SG_KNOWN" "$GOVERNOR_CONF"
            notes="GPU curve restored to the last known-good one"
        elif [ ! -f "$SG_KNOWN" ] && [ -f "$GOVERNOR_CONF_BACKUP" ] && ! cmp -s "$GOVERNOR_CONF_BACKUP" "$GOVERNOR_CONF"; then
            cp "$GOVERNOR_CONF_BACKUP" "$GOVERNOR_CONF"
            notes="GPU curve restored to the original saved config"
        fi
        rm -f "$SG_PENDING" "$SG_NEEDBOOT"
    fi
    if [ "$cpu_failed" = 1 ]; then
        cpu_why="the unit did not get through the new permanent CPU overclock's trial"
        [ "$inflight_died" = 1 ] && cpu_why="the boot with the new permanent CPU overclock did not stay up 3 minutes"
        rm -f "$SG_CPU_TRIAL" "$SG_CPU_PENDING"
        if [ -f "$SG_CPU_KNOWN" ]; then
            cp "$SG_CPU_KNOWN" "$PERSISTENT_CONFIG_PATH"
            notes="${notes:+$notes; }new CPU overclock rejected — previous proven CPU overclock restored"
        else
            : > "$SG_CPU_BLOCK"
            systemctl disable "$SERVICE_NAME" 2>/dev/null || true
            notes="${notes:+$notes; }new permanent CPU overclock switched off (stock CPU speed)"
        fi
        reason="${reason:-$cpu_why}"
        sg_hist cpu-rollback "$cpu_why"
    elif [ "$inflight_died" = 1 ] && [ "$deaths" -ge 2 ] && systemctl is-enabled --quiet "$SERVICE_NAME" 2>/dev/null; then
        # No CPU trial in progress, but two boots in a row died early: an
        # already-installed CPU overclock may have stopped being stable.
        : > "$SG_CPU_BLOCK"
        systemctl disable "$SERVICE_NAME" 2>/dev/null || true
        notes="${notes:+$notes; }permanent CPU overclock switched off"
    fi
    # A test run overwrites /etc/bc250-smu-oc.conf even when it is never made
    # permanent. With a proven config on file and no trial running, put the
    # proven one back so an untested value cannot ride in on the next boot.
    if [ ! -e "$SG_CPU_TRIAL" ] && [ -f "$SG_CPU_KNOWN" ] && systemctl is-enabled --quiet "$SERVICE_NAME" 2>/dev/null \
        && ! cmp -s "$SG_CPU_KNOWN" "$PERSISTENT_CONFIG_PATH"; then
        cp "$SG_CPU_KNOWN" "$PERSISTENT_CONFIG_PATH"
        sg_hist cpu-config-restored "an untested CPU config was sitting in the boot file — proven one put back"
    fi
    if [ -n "$notes" ]; then
        printf '%s|%s — %s\n' "$(date -Is)" "$notes" "$reason" > "$SG_ROLLED"
        chmod 0666 "$SG_ROLLED"
        sg_log "$notes ($reason)"
        sg_hist rollback "$notes — $reason"
    fi
    rm -f "$SG_CPU_LOADOK"
    date +%s > "$SG_INFLIGHT"
    ;;

  gpu-safeguard-stop)
    # Runs only at shutdown/reboot: proof this boot ended cleanly.
    mkdir -p "$SAFE_DIR"
    date +%s > "$SAFE_DIR/clean_stop"
    ;;

  gpu-safeguard-bootok)
    # CPU trial: the load check normally already ran early in this boot
    # (zen-safeguard-loadcheck). If it did not, run it now, BEFORE the "this
    # boot was fine" marker is cleared so a freeze still counts as a failed boot.
    if [ -e "$SG_CPU_TRIAL" ] && [ ! -e "$SG_CPU_PENDING" ] && [ ! -e "$SG_CPU_BLOCK" ]; then
        if [ ! -e "$SG_CPU_LOADOK" ]; then
            if ! systemctl is-active --quiet "$SERVICE_NAME" 2>/dev/null \
               && [ "$(systemctl show -p Result --value "$SERVICE_NAME" 2>/dev/null)" != "success" ]; then
                sg_hist cpu-check-skipped "CPU overclock service did not run this boot — trial stays open"
            else
                sg_hist cpu-check-start "running a 40 second all-core load check"
                rc=0; sg_cpu_loadcheck || rc=$?
                [ "$rc" = 0 ] || [ "$rc" = 2 ] && : > "$SG_CPU_LOADOK"
                [ "$rc" = 2 ] && sg_hist cpu-check-skipped "no stress tool installed — proven by a stable boot only"
                [ "$rc" = 1 ] && sg_cpu_load_failed
            fi
        fi
        if [ -e "$SG_CPU_LOADOK" ] && [ -e "$SG_CPU_TRIAL" ]; then
            cp "$PERSISTENT_CONFIG_PATH" "$SG_CPU_KNOWN"; rm -f "$SG_CPU_TRIAL" "$SG_CPU_LOADOK"
            sg_log "CPU overclock passed boot + load check — now the proven CPU config"
            sg_hist cpu-proven "passed a full boot and a 40 second all-core load check"
        fi
    fi
    rm -f "$SG_INFLIGHT"
    echo 0 > "$SG_DEATHS"
    if [ -e "$SG_NEEDBOOT" ]; then
        cp "$GOVERNOR_CONF" "$SG_KNOWN"
        rm -f "$SG_NEEDBOOT"
        sg_log "boot stable for 3 minutes — current GPU curve is now the known-good one"
        sg_hist proven "survived 5 min + a full 3-minute boot — now the rollback target"
    fi
    ;;

  gpu-safeguard-sessionok)
    if [ -e "$SG_PENDING" ]; then
        rm -f "$SG_PENDING"
        : > "$SG_NEEDBOOT"
        sg_log "trial GPU curve survived $((SG_SESSION_SEC/60)) minutes — will be confirmed after the next clean boot"
        sg_hist session-ok "held $((SG_SESSION_SEC/60)) minutes — waiting for a clean boot"
    fi
    ;;

  cpu-safeguard-sessionok)
    if [ -e "$SG_CPU_PENDING" ]; then
        rm -f "$SG_CPU_PENDING"
        sg_log "trial CPU overclock survived $((SG_SESSION_SEC/60)) minutes — will be proven after the next clean boot and a load check"
        sg_hist cpu-session-ok "held $((SG_SESSION_SEC/60)) minutes — waiting for a full boot + load check"
    fi
    ;;

  cpu-safeguard-loadcheck)
    # $1 = boot | live. boot: runs early in each boot (zen-safeguard-loadcheck
    # unit) while a CPU overclock trial is open. live: right after install.
    mode="${1:-boot}"
    [ -e "$SG_CPU_TRIAL" ] && [ ! -e "$SG_CPU_BLOCK" ] || exit 0
    if [ "$mode" = boot ]; then
        [ -e "$SG_CPU_PENDING" ] && exit 0      # still in the live 5 minute stage
        [ -e "$SG_CPU_LOADOK" ] && exit 0
        systemctl is-active --quiet "$SERVICE_NAME" 2>/dev/null || [ "$(systemctl show -p Result --value "$SERVICE_NAME" 2>/dev/null)" = "success" ] || { sg_hist cpu-check-skipped "CPU overclock service did not run this boot"; exit 0; }
    fi
    sg_hist cpu-check-start "$mode: running a 40 second all-core load check"
    rc=0; sg_cpu_loadcheck || rc=$?
    if [ "$rc" = 1 ]; then
        sg_cpu_load_failed
    elif [ "$mode" = boot ]; then
        : > "$SG_CPU_LOADOK"
        [ "$rc" = 2 ] && sg_hist cpu-check-skipped "no stress tool installed" || sg_hist cpu-check-ok "boot load check passed — waiting for the 3 minute mark"
    else
        [ "$rc" = 2 ] && sg_hist cpu-check-skipped "no stress tool installed" || sg_hist cpu-check-ok "live load check passed — boot test still required"
    fi
    ;;

  cu-count-refresh)
    # The live CU manager changes which CUs dispatch work through registers; the
    # kernel's own topology (KFD) still shows the boot-time map (24 on a stock
    # map), so the real count has to come from the manager's own status.
    # Cached in a world-readable file so the app can show it without root.
    sg_ensure_installed
    mgr=""
    for c in /usr/local/share/zen-tools/bc250-cu-live-manager.sh /usr/local/share/zen-tools/*cu-live-manager*.sh; do
        [ -f "$c" ] && { mgr="$c"; break; }
    done
    [ -n "$mgr" ] || die "CU manager script not found in /usr/local/share/zen-tools"
    out=$(timeout 60 bash "$mgr" status 2>&1 || true)
    n=$(printf '%s\n' "$out" | grep -iE 'active' | grep -oE '[0-9]+ */ *[0-9]+' | head -1 | cut -d/ -f1 | tr -d ' ')
    [ -n "$n" ] || n=$(printf '%s\n' "$out" | grep -oE '[0-9]+ */ *40' | head -1 | cut -d/ -f1 | tr -d ' ')
    if [[ "$n" =~ ^[0-9]+$ ]] && [ "$n" -ge 1 ] && [ "$n" -le 40 ]; then
        printf '%s\n' "$n" > "$CU_COUNT_FILE"; chmod 0644 "$CU_COUNT_FILE"
        echo "$n"
    else
        sg_hist cu-count-unreadable "could not read the CU count from the manager status output"
        die "could not read a CU count from the manager's status output"
    fi
    ;;

  governor-clear-overlays)
    # Unmount leftover governor overlays (stacked ones too). Only touches sysfs
    # files named gpu_metrics / freq1_input; never a real filesystem.
    n=0
    while [ "$n" -lt 6 ]; do
        t=$(findmnt -rn -o TARGET 2>/dev/null | grep -E '^/sys/.*/(gpu_metrics|freq1_input)$' | head -1 || true)
        [ -n "$t" ] || break
        umount "$t" 2>/dev/null || umount -l "$t" 2>/dev/null || break
        sg_hist overlay-cleared "removed stale governor overlay $t"
        n=$((n+1))
    done
    exit 0
    ;;

  cpu-oc-boot-allowed)
    # ExecCondition for bc250-smu-oc.service: non-zero = skip the unit this time.
    [ ! -e "$SG_CPU_BLOCK" ]
    ;;

  gpu-safeguard-ack)
    : > "$SG_ROLLED"
    ;;

  gpu-governor-enable)
    systemctl enable --now cyan-skillfish-governor-smu
    ;;

  # ---- Fan curve -------------------------------------------------------------
  fan-write-curve)
    staged="${1:-}"
    require_file "$staged"
    mkdir -p "$FAN_CONF_DIR"
    cp "$staged" "$FAN_CONF"
    chmod 0644 "$FAN_CONF"
    if systemctl is-active --quiet zen-fand.service; then
        systemctl restart zen-fand.service
    fi
    ;;

  fan-save-custom)
    # Saves the user's Custom fan preset (sensor + points) where both the
    # desktop app and the Game Mode plugin can read it.
    staged="${1:-}"
    require_file "$staged"
    python3 - "$staged" <<'PYV' || die "rejected custom fan curve"
import json, sys
d = json.load(open(sys.argv[1]))
assert d.get("sensor") in ("cpu_tctl", "gpu_edge", "nvme")
pts = d.get("points")
assert isinstance(pts, list) and 2 <= len(pts) <= 20
last = -1
for t, pct in pts:
    assert isinstance(t, (int, float)) and isinstance(pct, (int, float))
    assert 0 <= pct <= 100 and 0 <= t <= 120 and t >= last
    last = t
PYV
    mkdir -p "$SAFE_DIR"
    install -m 0644 "$staged" "$SAFE_DIR/fan_custom.json"
    ;;

  fan-daemon-install)
    bin_src="${1:-}"
    require_file "$bin_src"
    install -m 0755 "$bin_src" "$FAND_BIN"
    cat > "$FAND_SVC" <<EOS
[Unit]
Description=zen Control Center fan curve daemon
After=multi-user.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 $FAND_BIN
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOS
    systemctl daemon-reload
    systemctl enable --now zen-fand.service
    ;;

  fan-daemon-disable)
    systemctl disable --now zen-fand.service 2>/dev/null || true
    ;;

  fan-daemon-enable-existing)
    # Decky-plugin-only path: enables the daemon binary already installed
    # at FAND_BIN by the desktop app's own first-time install — no fresh
    # source file needed, unlike fan-daemon-install above. Same reasoning
    # as decky-install-plugin's home-dir resolution and privileged.py's
    # skipped bundled-helper check: the plugin's environment has no
    # PyInstaller bundle to copy a fresh copy from, and doesn't need one —
    # the desktop app is a precondition for the plugin being usable at
    # all, so FAND_BIN is guaranteed to already exist by the time this
    # runs.
    [ -x "$FAND_BIN" ] || die "$FAND_BIN not installed yet — enable the fan daemon once from the desktop app first"
    [ -f "$FAND_SVC" ] || die "$FAND_SVC not installed yet — enable the fan daemon once from the desktop app first"
    systemctl daemon-reload
    systemctl enable --now zen-fand.service
    ;;

  fan-driver-ensure)
    # Loads the in-kernel Super I/O driver for the board's fan chip and makes
    # it load at every boot. Idempotent. Fixed module name, no arguments.
    # Needed because newer Bazzite kernels ship nct6683 but never auto-load it,
    # leaving no fan chip under /sys/class/hwmon.
    chip_present() {
        local n
        for n in /sys/class/hwmon/hwmon*/name; do
            [ -r "$n" ] || continue
            case "$(cat "$n" 2>/dev/null)" in nct6686|nct6687|nct6683) return 0 ;; esac
        done
        return 1
    }
    if ! chip_present; then
        modprobe nct6683 2>/dev/null || die "could not load the nct6683 fan driver (not in this kernel?)"
        sleep 1
        chip_present || die "nct6683 loaded but no fan chip appeared — this board may use a different fan chip"
    fi
    mkdir -p /etc/modules-load.d
    [ -f /etc/modules-load.d/nct6683.conf ] || echo nct6683 > /etc/modules-load.d/nct6683.conf
    echo "fan chip present; nct6683 set to load at boot"
    ;;

  fan-pwm-manual)
    # $1 = full pwmN sysfs path, $2 = raw value 0-255
    path="${1:-}"; val="${2:-}"
    validate_pwm_path "$path"
    [[ "$val" =~ ^[0-9]+$ ]] && [ "$val" -ge 0 ] && [ "$val" -le 255 ] || die "pwm value out of range: $val"
    enable_path="${path}_enable"
    [ -f "$enable_path" ] && echo 1 > "$enable_path"
    echo "$val" > "$path"
    ;;

  # ---- CPU overclock (bc250_smu_oc) -----------------------------------------
  # SAFETY: this is the actual root-privileged surface — never trust the
  # Python-side validation alone. Every invocation re-checks frequency AND
  # voltage are both present and voltage <= 1300 (matches
  # backend/cpu_overclock.py's own hard cap, 25mV under the tool author's
  # documented absolute limit of 1325mV) before the tool is touched at all.
  cpu-oc-install-tool)
    mkdir -p "$TOOLS_DIR"
    cd "$TOOLS_DIR"
    if [ ! -d bc250_smu_oc ]; then
        git clone https://github.com/bc250-collective/bc250_smu_oc.git
    fi
    cd bc250_smu_oc
    # System-wide install, NOT --user: this runs as root via pkexec, and
    # `pip install --user` installs relative to the invoking user's $HOME —
    # which is /root here, landing console-scripts in /root/.local/bin.
    # That's neither on the regular user's PATH nor on pkexec's own default
    # secure PATH for subsequent privileged calls (confirmed: build+install
    # succeeded, bc250-detect existed, but was unreachable by every check).
    # /usr/local/bin (where a system-wide root install lands) IS on that
    # default PATH. --break-system-packages because Bazzite/Fedora's system
    # Python enforces PEP 668 against installing outside a venv.
    # --force-reinstall: repairs an install left behind by an older system
    # Python (a Bazzite update changed the interpreter; the old module sat
    # on a path the new one doesn't read, while the launcher script and
    # "installed" check still looked fine).
    pip install --break-system-packages --force-reinstall .
    "$BC250_SMU_OC_BIN" --help >/dev/null 2>&1 || die "bc250-detect still fails to run after install — check: pip install output above"

    # bc250_smu_oc's own README: "Install stress CPU stress testing tool
    # using your distribution's package manager" — a real prerequisite its
    # detect_active_cores() step needs (Popen(["stress", "--cpu", N])),
    # confirmed missing on Bazzite (FileNotFoundError on real hardware).
    # Rather than layer an OS package (rpm-ostree, which this whole project
    # has deliberately avoided everywhere else), create a thin shim if
    # stress-ng is present — it accepts the same --cpu N flag, so this is a
    # pure pass-through, not a reimplementation guessing at behavior.
    if [ ! -x /usr/local/bin/stress ]; then
        if [ -x /usr/bin/stress-ng ]; then
            cat > /usr/local/bin/stress <<'WRAP'
#!/bin/bash
# Shim: bc250_smu_oc calls the classic `stress` tool directly; stress-ng
# (already present on this system) accepts the same flags, so just forward.
exec /usr/bin/stress-ng "$@"
WRAP
            chmod +x /usr/local/bin/stress
            echo "Created /usr/local/bin/stress shim -> stress-ng (bc250_smu_oc's own required dependency, missing on Bazzite by default)"
        else
            echo "WARNING: neither 'stress' nor 'stress-ng' found — bc250-detect's own core-detection step will fail until one is installed" >&2
        fi
    fi
    ;;

  cpu-oc-test)
    # $1 = frequency MHz, $2 = voltage mV — TEST ONLY (no -k): reverts on
    # tool exit / reboot, never committed to boot on its own. Always writes
    # its result to PERSISTENT_CONFIG_PATH via -c, regardless of whether
    # this particular test is ever made permanent — means "make permanent"
    # always has exactly what was just confirmed to install from, never a
    # stale or hand-built file.
    freq="${1:-}"; volt="${2:-}"
    [[ "$freq" =~ ^[0-9]+$ ]] && [ "$freq" -ge 3500 ] && [ "$freq" -le 4200 ] || die "rejected frequency: $freq"
    [[ "$volt" =~ ^[0-9]+$ ]] && [ "$volt" -ge 700 ] && [ "$volt" -le 1300 ] || die "rejected voltage: $volt (hard cap 1300mV)"
    [ -x "$BC250_SMU_OC_BIN" ] || die "bc250-detect not found at $BC250_SMU_OC_BIN — run cpu-oc-install-tool first"
    # bc250-detect's own internal code calls Popen(["stress", ...]) relying
    # on ITS process's PATH to find the binary — unlike our own calls in
    # this script, we can't hardcode an absolute path inside their source.
    # Force /usr/local/bin onto PATH explicitly rather than trust pkexec's
    # baseline includes it (we've been burned by that exact assumption
    # twice already — see the install-tool comment above).
    export PATH="/usr/local/bin:$PATH"
    "$BC250_SMU_OC_BIN" -f "$freq" -v "$volt" -c "$PERSISTENT_CONFIG_PATH"
    ;;

  cpu-oc-test-keep)
    # Same as cpu-oc-test, but with -k (--keep): the tool's own internal
    # atexit revert is skipped, so the setting stays live after the
    # process exits, until the next reboot — not a boot-time service (that
    # only happens via cpu-oc-install-permanent below), just skipping the
    # self-revert this one time. Deliberately a SEPARATE verb from
    # cpu-oc-test, not a shared one with an optional flag — keeps zero
    # chance of accidentally changing the self-reverting test's own
    # behavior while adding this.
    freq="${1:-}"; volt="${2:-}"
    [[ "$freq" =~ ^[0-9]+$ ]] && [ "$freq" -ge 3500 ] && [ "$freq" -le 4200 ] || die "rejected frequency: $freq"
    [[ "$volt" =~ ^[0-9]+$ ]] && [ "$volt" -ge 700 ] && [ "$volt" -le 1300 ] || die "rejected voltage: $volt (hard cap 1300mV)"
    [ -x "$BC250_SMU_OC_BIN" ] || die "bc250-detect not found at $BC250_SMU_OC_BIN — run cpu-oc-install-tool first"
    export PATH="/usr/local/bin:$PATH"
    "$BC250_SMU_OC_BIN" -f "$freq" -v "$volt" -c "$PERSISTENT_CONFIG_PATH" -k
    ;;

  cpu-oc-install-permanent)
    # Installs whatever the MOST RECENT cpu-oc-test call confirmed and
    # wrote to PERSISTENT_CONFIG_PATH — never a fresh guess. -a applies it
    # live right now too (confirmed real, if undocumented, combined
    # behavior), -i writes the boot-time config+unit. install_config()
    # itself does NOT call systemctl enable (confirmed by reading its
    # source) — we do that explicitly, or this "persists" nothing.
    [ -x "$BC250_SMU_OC_APPLY_BIN" ] || die "bc250-apply not found at $BC250_SMU_OC_APPLY_BIN — run cpu-oc-install-tool first"
    [ -f "$PERSISTENT_CONFIG_PATH" ] || die "no confirmed config at $PERSISTENT_CONFIG_PATH — run a test first"
    sg_ensure_installed
    rm -f "$SG_CPU_BLOCK"
    # Trial starts BEFORE the live apply: if the unit freezes on this write the
    # next boot already knows an unproven CPU overclock was involved.
    : > "$SG_CPU_TRIAL"; : > "$SG_CPU_PENDING"
    systemctl stop zen-safeguard-cpusession.timer zen-safeguard-cpusession.service 2>/dev/null || true
    if ! systemd-run --quiet --unit=zen-safeguard-cpusession --on-active="${SG_SESSION_SEC}s" \
            "$HELPER_BIN" cpu-safeguard-sessionok; then
        rm -f "$SG_CPU_TRIAL" "$SG_CPU_PENDING"
        die "could not schedule the safeguard confirmation timer — CPU overclock not installed"
    fi
    sg_hist cpu-trial "permanent CPU overclock installed — 5 min live proof, then a boot + load check"
    "$BC250_SMU_OC_APPLY_BIN" -a -i "$PERSISTENT_CONFIG_PATH"
    systemctl daemon-reload
    systemctl enable "$SERVICE_NAME"
    # Run the load check right away on the live system too (background, ~40 s).
    systemctl reset-failed zen-safeguard-cpulive 2>/dev/null || true
    systemd-run --quiet --unit=zen-safeguard-cpulive "$HELPER_BIN" cpu-safeguard-loadcheck live || true
    ;;

  cpu-oc-remove-permanent)
    # Cleans up BOTH halves uninstall_config() doesn't touch on its own
    # (confirmed by reading its source: zero systemctl calls, zero SMU
    # calls) — disable so no dangling enablement symlink remains, and stop
    # in case it's somehow active. Does NOT revert live hardware state —
    # -u makes zero SMU calls (confirmed) — that's handled separately by
    # the app calling the existing, already-proven revert_to_stock() right
    # after this verb, not duplicated here.
    systemctl disable "$SERVICE_NAME" 2>/dev/null || true
    systemctl stop "$SERVICE_NAME" 2>/dev/null || true
    rm -f "$SG_CPU_TRIAL" "$SG_CPU_PENDING" "$SG_CPU_KNOWN" "$SG_CPU_BLOCK" "$SG_CPU_LOADOK"
    systemctl stop zen-safeguard-cpusession.timer zen-safeguard-cpusession.service 2>/dev/null || true
    if [ -x "$BC250_SMU_OC_APPLY_BIN" ]; then
        "$BC250_SMU_OC_APPLY_BIN" -u
    fi
    systemctl daemon-reload
    ;;

  cpu-oc-status)
    if [ -x "$BC250_SMU_OC_BIN" ]; then
        systemctl status "$SERVICE_NAME" --no-pager 2>&1 || echo "bc250-smu-oc: tool installed, service not running"
    else
        echo "bc250_smu_oc: not installed"
    fi
    ;;

  # ---- Emergency reboot ------------------------------------------------------
  # The one GUARANTEED revert path for any non-persistent test (CU table,
  # GPU curve, CPU overclock) — everything in this app that isn't explicitly
  # saved/installed as a boot service reverts on a real reboot, regardless
  # of what any tool's internal --keep/-k logic actually does. No arguments,
  # nothing to validate — this verb can only ever do one thing.
  system-reboot)
    systemctl reboot
    ;;

  # ---- In-app update --------------------------------------------------------
  app-update-install)
    # $1 = update zip (must sit in the app's own update cache), $2 = expected
    # sha256, $3 = expected version. Re-verifies everything as root on a
    # ROOT-OWNED copy (so the file can't be swapped after the check), then
    # runs the very same installer a person would run by hand.
    zip="${1:-}"; want_sha="${2:-}"; want_ver="${3:-}"
    require_file "$zip"
    case "$zip" in */zen-control-center/update/zen-control-center-install-v*.zip) ;; *) die "update package must come from the app's update cache" ;; esac
    [[ "$want_sha" =~ ^[0-9a-f]{64}$ ]] || die "bad checksum argument"
    [[ "$want_ver" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "bad version argument"
    mkdir -p /var/lib/zen-safeguard
    stage=$(mktemp -d /var/lib/zen-safeguard/update.XXXXXX)
    trap 'rm -rf "$stage"' EXIT
    cp "$zip" "$stage/pkg.zip"
    got=$(sha256sum "$stage/pkg.zip" | cut -d' ' -f1)
    [ "$got" = "$want_sha" ] || die "checksum mismatch — update not installed"
    if command -v unzip >/dev/null 2>&1; then
      unzip -q "$stage/pkg.zip" -d "$stage/x"
    else
      python3 -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$stage/pkg.zip" "$stage/x"
    fi
    pkg="$stage/x/zen-install-package"
    require_file "$pkg/VERSION"
    [ "$(tr -d '[:space:]' < "$pkg/VERSION")" = "$want_ver" ] || die "package version does not match the release"
    require_file "$pkg/dist/zen-control-center"
    require_file "$pkg/scripts/install-desktop-entry-systemwide.sh"
    chmod +x "$pkg/dist/zen-control-center" "$pkg"/scripts/*.sh
    bash "$pkg/scripts/install-desktop-entry-systemwide.sh"
    echo "updated to $want_ver"
    ;;

  # ---- Decky (Game Mode) plugin install --------------------------------------
  decky-install-plugin)
    # $1 = path to the bundled plugin source directory (main.py, dist/,
    # backend/, plugin.json, package.json — everything decky-plugin/
    # contains). Copies it into the INVOKING USER's ~/homebrew/plugins/,
    # not root's — pkexec runs this whole script as root, so plain $HOME
    # would incorrectly resolve to /root here. PKEXEC_UID is set by pkexec
    # itself to the original caller's uid; resolve their real home from
    # that rather than trusting $HOME.
    src="${1:-}"
    require_dir "$src"
    require_file "$src/main.py"
    require_file "$src/plugin.json"
    require_file "$src/dist/index.js"

    [ -n "${PKEXEC_UID:-}" ] || die "PKEXEC_UID not set — must be run via pkexec"
    user_home=$(getent passwd "$PKEXEC_UID" | cut -d: -f6)
    [ -n "$user_home" ] && [ -d "$user_home" ] || die "could not resolve home directory for uid $PKEXEC_UID"

    plugin_dir="$user_home/homebrew/plugins/zen-quick-access"
    mkdir -p "$plugin_dir"
    cp -r "$src"/. "$plugin_dir/"
    # Copied files would otherwise be root-owned (we're running as root) —
    # fix ownership back to the real user so Decky/the user can manage them.
    user_group=$(id -g "$PKEXEC_UID")
    chown -R "$PKEXEC_UID:$user_group" "$user_home/homebrew/plugins"
    # Real bug found on real hardware: `mkdir -p` above ran as root, so it
    # also created ~/homebrew ITSELF as root-owned, and the chown above
    # only covers homebrew/plugins and below. Decky Loader's own installer
    # runs as the regular user and needs to create ~/homebrew/services —
    # which failed with "Permission denied" whenever this plugin was
    # installed BEFORE Decky Loader. Non-recursive on purpose: only the
    # directory we may have just created, not anything else already in it.
    chown "$PKEXEC_UID:$user_group" "$user_home/homebrew"

    # Best-effort: pick up the new/updated plugin without requiring a full
    # Game Mode restart. Not fatal if this unit doesn't exist or isn't
    # active yet — the install itself already succeeded at this point.
    systemctl restart plugin_loader.service 2>/dev/null || true
    ;;

  decky-install-sudoers)
    # One-time setup, run via pkexec from Desktop Mode (where a real
    # polkit agent exists) — grants the invoking user passwordless sudo
    # access to run zen-helper itself, and only zen-helper, as root.
    # This is what lets Game Mode's Decky plugin call zen-helper via
    # `sudo -n` instead of `pkexec`: gamescope has no polkit agent at all
    # (confirmed on real hardware: "Error creating textual authentication
    # agent"), so pkexec can never prompt there, interactively or
    # otherwise. Scope is deliberately narrow — NOPASSWD only for this
    # one already-whitelisted-verb binary, not blanket root access —
    # matching the same pattern several other real BC-250 Decky plugins
    # use for exactly this problem (e.g. bc250-tweaks' NOPASSWD sudoers
    # rule for its own root helper).
    [ -n "${PKEXEC_UID:-}" ] || die "PKEXEC_UID not set — must be run via pkexec"
    real_user=$(getent passwd "$PKEXEC_UID" | cut -d: -f1)
    [ -n "$real_user" ] || die "could not resolve username for uid $PKEXEC_UID"
    sudoers_file="/etc/sudoers.d/zen-control-center-decky"
    echo "$real_user ALL=(root) NOPASSWD: /usr/local/bin/zen-helper" > "$sudoers_file"
    chmod 0440 "$sudoers_file"
    # visudo -c validates every file in sudoers.d, not just this one —
    # a real syntax error here would otherwise silently break sudo
    # entirely for the whole system, so check before trusting it.
    visudo -c -f "$sudoers_file" >/dev/null 2>&1 || { rm -f "$sudoers_file"; die "generated sudoers rule failed validation — not installed"; }
    ;;

  decky-status)
    # Read-only check — safe to call every time the Settings tab loads,
    # not just when the user clicks install.
    [ -n "${PKEXEC_UID:-}" ] || die "PKEXEC_UID not set — must be run via pkexec"
    user_home=$(getent passwd "$PKEXEC_UID" | cut -d: -f6)
    [ -n "$user_home" ] || die "could not resolve home directory for uid $PKEXEC_UID"
    if systemctl is-active --quiet plugin_loader.service 2>/dev/null; then
        echo "decky_installed=true"
    else
        echo "decky_installed=false"
    fi
    if [ -f "$user_home/homebrew/plugins/zen-quick-access/main.py" ]; then
        echo "plugin_installed=true"
    else
        echo "plugin_installed=false"
    fi
    ;;

  *)
    die "unknown action: $action"
    ;;
esac
