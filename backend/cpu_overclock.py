"""
CPU Overclock tab — wraps bc250_smu_oc (bc250-collective/bc250_smu_oc),
following the same architecture pattern as the GPU governor
(cyan-skillfish-governor-smu): a real CLI tool + a config file + a systemd
service, all driven through zen-helper.

SAFETY — read before touching this file. The tool's own README documents a
real, named bricking case: "Increasing the CPU frequency without
undervolting will result in uncapped Vid scaling & destroy your hardware!
(I have managed to permanently brick one BC-250 in this way.) Always make
sure that CPU core voltage ('Vid') does not exceed 1.325V under any
circumstances!"

Two hard rules follow directly from that, enforced in _validate() below —
not just suggested in the UI, and not raisable by any caller, advanced
mode included:
  1. Voltage is ALWAYS required alongside frequency. There is no
     frequency-only code path anywhere in this module — that's the exact
     misuse pattern the author describes bricking a board with.
  2. Vid is hard-capped at 1300mV — 25mV under the author's own absolute
     limit of 1325mV.
zen-helper.sh enforces the same two rules independently (belt-and-
suspenders, since that script is the actual root-privileged surface).

STATUS: uses the tool's real, documented CLI (bc250-detect, bc250-apply —
see bc250-collective/bc250_smu_oc and elektricm.github.io/amd-bc250-docs)
rather than a guessed config file format, specifically to avoid repeating
the mistake made early on with the GPU governor's config.toml (assuming a
schema instead of reading the real file).

Persistence (make_permanent/remove_permanent) — read this before touching
either function. Confirmed by reading bc250_apply.py's actual source:
  - The code that runs at every future boot (apply_config(), via the
    installed systemd service) does ZERO stress-testing or throttle
    detection — it's a raw, range-checked SMU write. All the real safety
    (the stepping, the stability checking) happens once, in bc250-detect,
    right now — not on every subsequent boot. A value confirmed stable
    under today's thermal/load conditions gets blindly reapplied under
    whatever conditions exist at every future boot, with no re-validation.
  - The persisted config needs a "scale" value bc250-detect computes
    internally (visible in this project's own test output: "using scale
    -13", "-29", etc.) — there is no way to construct a valid config from
    a bare (freq, voltage) pair ourselves. So make_permanent() does NOT
    take arbitrary values — it installs whatever the most recent
    test_setting()/auto_tune() call already confirmed and wrote to
    PERSISTENT_CONFIG_PATH (via -c, added to every test call specifically
    for this reason), never a fresh guess.
  - install_config() never calls `systemctl enable` itself (confirmed by
    reading its source — it only prints the instruction). zen-helper.sh's
    cpu-oc-install-permanent verb does that explicitly, or nothing
    persists across a reboot despite "looking" installed.
  - uninstall_config() (-u) makes ZERO SMU calls — confirmed by reading
    its source, it only deletes the config file and systemd unit. It does
    NOT revert whatever's currently live. remove_permanent() below
    therefore does two separate things: the uninstall verb, THEN a
    normal revert_to_stock() call — a real, complete undo needs both.
"""
import os

from backend.privileged import run as priv_run, HelperError

CPU_VID_HARD_MAX_MV = 1300    # 25mV under the tool author's own absolute limit (1325mV) — never raised, any mode
CPU_VID_HARD_MIN_MV = 700     # sane floor; undervolting below this is unexplored territory
CPU_FREQ_HARD_MIN_MHZ = 3500  # the tool's own real enforced floor — confirmed from its source (bc250_limits.py): rejects anything below stock with "Cannot overclock below stock frequency!"
CPU_FREQ_HARD_MAX_MHZ = 4200  # above the highest community-reported figure (4000MHz); hard ceiling regardless

SERVICE_NAME = "bc250-smu-oc"
PERSISTENT_CONFIG_PATH = "/etc/bc250-smu-oc.conf"  # matches zen-helper.sh's PERSISTENT_CONFIG_PATH exactly


def _validate(freq_mhz, voltage_mv):
    if freq_mhz is None or voltage_mv is None:
        raise ValueError(
            "CPU frequency and voltage must always be set together — the tool's own "
            "author documents a real bricking case from raising frequency without pairing "
            "an explicit voltage. This app refuses a frequency-only or voltage-only change."
        )
    if not (CPU_VID_HARD_MIN_MV <= voltage_mv <= CPU_VID_HARD_MAX_MV):
        raise ValueError(
            f"voltage {voltage_mv}mV outside the hard-enforced {CPU_VID_HARD_MIN_MV}-"
            f"{CPU_VID_HARD_MAX_MV}mV range (ceiling is 25mV under bc250_smu_oc's own "
            "documented absolute limit of 1325mV — never raised regardless of mode)"
        )
    if not (CPU_FREQ_HARD_MIN_MHZ <= freq_mhz <= CPU_FREQ_HARD_MAX_MHZ):
        raise ValueError(f"frequency {freq_mhz}MHz outside sane {CPU_FREQ_HARD_MIN_MHZ}-{CPU_FREQ_HARD_MAX_MHZ}MHz range")


BC250_SMU_OC_BIN = "/usr/local/bin/bc250-detect"  # matches zen-helper.sh's BC250_SMU_OC_BIN exactly


def is_permanent_enabled():
    """Unprivileged — `systemctl is-enabled` on a system unit is a plain
    read of a symlink under /etc/systemd/system, no root needed. Same
    pattern already used for the fan daemon's status check, safe to call
    at app startup with no surprise auth prompt."""
    import subprocess
    return subprocess.run(
        ["systemctl", "is-enabled", "--quiet", SERVICE_NAME]
    ).returncode == 0


_HEALTH_CACHE = {"t": 0.0, "v": "missing"}


def tool_health():
    """
    "missing" (launcher not on disk), "broken" (launcher exists but fails
    to run — the real-world case: a Bazzite update bumped the system
    Python, so the pip-installed module is no longer on the new
    interpreter's path and the launcher dies with ModuleNotFoundError),
    or "ok". Unprivileged: the --help path imports the module but touches
    no hardware. Cached for 20s because read_state() is polled.
    """
    import subprocess, time
    now = time.time()
    if now - _HEALTH_CACHE["t"] < 20:
        return _HEALTH_CACHE["v"]
    if not os.access(BC250_SMU_OC_BIN, os.X_OK):
        v = "missing"
    else:
        try:
            # Clean environment: when this runs inside Decky's own Python (or a
            # PyInstaller app) the inherited PYTHON*/LD_LIBRARY_PATH can make a
            # healthy launcher look broken. Run it as a plain system process.
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith("PYTHON") and k not in ("LD_LIBRARY_PATH", "LD_PRELOAD")}
            env["PATH"] = "/usr/local/bin:/usr/bin:/bin"
            r = subprocess.run([BC250_SMU_OC_BIN, "--help"], capture_output=True, timeout=10, env=env)
            v = "ok" if r.returncode == 0 else "broken"
        except (OSError, subprocess.TimeoutExpired):
            v = "broken"
    _HEALTH_CACHE.update(t=now, v=v)
    return v


def live_cpu_mhz():
    """Highest per-core clock from /proc/cpuinfo, or None."""
    try:
        with open("/proc/cpuinfo") as fh:
            vals = [float(l.split(":")[1]) for l in fh if l.startswith("cpu MHz")]
        return max(vals) if vals else None
    except (OSError, ValueError, IndexError):
        return None


def _saved_freq_mhz(text):
    import re
    m = re.search(r"^\s*frequency\s*=\s*(\d+)", text or "", re.M)
    return int(m.group(1)) if m else None


def read_state():
    """
    Checking install status no longer goes through pkexec — a plain file
    check on the known install location doesn't need privilege (regular
    files under /usr/local/bin are readable/executable-checkable by anyone,
    same reasoning already used to fix the PATH bug in zen-helper.sh
    tonight). This matters because it lets the UI check status silently at
    app startup — a privileged status check would mean a surprise password
    prompt on every single launch just to see if a button should be
    disabled, which would be a bad trade for that little information.
    """
    health = tool_health()
    installed = health == "ok"
    confirmed_text = None
    if os.path.isfile(PERSISTENT_CONFIG_PATH):
        try:
            with open(PERSISTENT_CONFIG_PATH) as fh:
                confirmed_text = fh.read().strip()
        except OSError:
            confirmed_text = None
    permanent = is_permanent_enabled()
    saved_freq = _saved_freq_mhz(confirmed_text)
    return {
        "installed": installed,
        "tool_health": health,
        "tool_broken": health == "broken",
        "live_mhz": live_cpu_mhz(),
        # The saved file is just the LAST TEST's result — it is only the
        # live boot config when the permanent service is enabled. Callers
        # must not present saved_freq_mhz as "active" on its own.
        "saved_freq_mhz": saved_freq,
        "active_freq_mhz": saved_freq if permanent else None,
        "permanent_enabled": permanent,
        "has_confirmed_config": os.path.isfile(PERSISTENT_CONFIG_PATH),
        # Raw file content, not a parsed frequency/voltage — this file is
        # written by bc250-detect (third-party), and its exact format
        # isn't confirmed documentation we have, just observed. Showing
        # it verbatim is honest; parsing and guessing wrong would show a
        # confident-looking but potentially incorrect tier match.
        "confirmed_config_text": confirmed_text,
        "note": "",
        "custom": read_custom(),
    }


def _custom_path():
    """Where the app saved Custom. The desktop app runs as the user; the Decky
    plugin runs as root, so there fall back to the user's home that has it."""
    own = os.path.expanduser("~/.config/zen-control-center/cpu_custom.json")
    if os.path.exists(own) or os.geteuid() != 0:
        return own
    import glob
    found = sorted(glob.glob("/home/*/.config/zen-control-center/cpu_custom.json"))
    return found[0] if found else own


def read_custom():
    import json
    try:
        with open(_custom_path()) as fh:
            d = json.load(fh)
        _validate(d["freq_mhz"], d["voltage_mv"])
        return {"freq_mhz": int(d["freq_mhz"]), "voltage_mv": int(d["voltage_mv"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_custom(freq_mhz, voltage_mv):
    """Keep a vetted setting as the Custom preset. Vetted = this exact
    frequency is the permanently-installed one AND it has passed the
    safeguard (5 min live + clean boot + all-core load check)."""
    import json
    from backend import gpu_tuner
    _validate(freq_mhz, voltage_mv)
    st = read_state()
    sf = gpu_tuner.safeguard_state()
    if not st["permanent_enabled"] or st["active_freq_mhz"] != int(freq_mhz):
        raise ValueError("install these exact values as permanent first — Custom can only hold a setting that has been installed and vetted")
    if sf.get("cpu_trial") or not sf.get("cpu_has_proven"):
        raise ValueError("this overclock is still on trial — it must pass the 5-minute test, a restart and the load check first")
    os.makedirs(os.path.dirname(_custom_path()), exist_ok=True)
    with open(_custom_path(), "w") as fh:
        json.dump({"freq_mhz": int(freq_mhz), "voltage_mv": int(voltage_mv)}, fh)
    return read_custom()


def install_tool():
    """Install OR repair: git clone + system-wide pip install (forced, so a
    stale install under an older Python is rebuilt for the current one).
    Long timeout — a plain config write finishes in well under a second,
    but this does a real git clone plus a pip install, which can easily
    exceed the default 60s (this is exactly what failed in first-round
    testing: hit the default timeout, git clone never completed)."""
    out = priv_run("cpu-oc-install-tool", timeout=300)
    _HEALTH_CACHE["t"] = 0.0  # force a fresh health check
    return out


# ---------------------------------------------------------------- Auto-tune tiers
# NOT a custom stepping algorithm we invented — bc250-detect already IS an
# auto-tuner (confirmed by reading its source): it steps toward whatever
# (freq, vid) target it's given, holds each step to check for throttling/
# instability, and falls back to the last confirmed-safe point if it can't
# reach the target. These three tiers are just different target ceilings to
# aim that existing logic at, sourced as follows:
#   LOW  — 3700MHz @ 1231mV: not a doc citation, this is what was ACTUALLY
#          tested and confirmed working on this exact board tonight.
#   MID  — 3900MHz @ 1260mV: real community territory (one user's actual
#          achieved result was 3800MHz on their own board — PlugWorld build
#          log, an overclock.conf they posted).
#   HIGH — 4000MHz @ 1275mV: the tool's own README ceiling ("up to 4GHz @
#          1275mV reported") — explicitly NOT guaranteed; that same source
#          says plainly not every board reaches it ("I can only reach 3.8").
# All three sit within this module's own hard caps regardless.
AUTO_TUNE_TIERS = {
    "low": {"freq_mhz": 3700, "voltage_mv": 1218, "label": "Low — validated on this board (real bc250-detect output: 3700MHz @ 1218mV confirmed)"},
    "mid": {"freq_mhz": 3850, "voltage_mv": 1250, "label": "Mid — INTERPOLATED, not directly tested (linearly estimated between the real Low and prior Mid data points, rounded up 5mV for margin). Test before trusting, same as any tier — but treat this one with a bit more caution than Low/High until it's been confirmed stable here."},
    "high": {"freq_mhz": 3950, "voltage_mv": 1275, "label": "High — validated on this board (real bc250-detect output: 3950MHz @ 1275mV, clean single run, 5mV margin)."},
}
# "extreme" (4000MHz @ 1275mV) removed — confirmed inconsistent on this
# board (one clean run, one crash, 0mV margin), not something to offer as
# a normal preset tier in a shipped product. Still reachable via Manual
# entry for anyone who wants to test it deliberately, same as any other
# frequency/voltage pair within the module's hard caps.


def auto_tune(tier):
    if tier not in AUTO_TUNE_TIERS:
        raise ValueError(f"unknown tier '{tier}' — must be one of {sorted(AUTO_TUNE_TIERS)}")
    spec = AUTO_TUNE_TIERS[tier]
    return test_setting(spec["freq_mhz"], spec["voltage_mv"])


def revert_to_stock():
    """
    Runs a small, fast detect cycle at the documented stock reference point
    (3500MHz @ 1180mV — see module/UI docs for sourcing) and lets it exit
    normally, triggering the tool's own built-in atexit revert-to-defaults.
    Not a dedicated "reset" API — the tool has none (confirmed by reading
    its source: no --reset/--revert flag, no queryable factory-default
    function). This is the same code path as test_setting(), just aimed at
    a target that should need minimal probing since it's already ~stock.
    Emergency Reboot remains the only 100%-guaranteed fallback if this
    doesn't help or the system becomes unresponsive.
    """
    return test_setting(3500, 1180)


def test_setting(freq_mhz, voltage_mv):
    """
    Runs `bc250-detect -f <freq> -v <voltage>` WITHOUT -k — a live test that
    reverts when the tool exits / on reboot, never committed to boot.

    Long timeout is load-bearing, not just generous: -k does exactly one
    thing (confirmed by reading the tool's actual source) — it skips an
    atexit-registered revert-to-stock callback that otherwise fires
    automatically on normal process exit. We never pass -k, so that
    automatic revert is our real safety net. BUT atexit callbacks do not
    run on SIGKILL, which is what subprocess.run(timeout=...) sends on
    timeout. The tool's stability-detection loop holds each step for ~10s
    with retries, so a real run can easily exceed a short timeout — if our
    own timeout fires mid-probe, the built-in revert never runs, and an
    unconfirmed, untested value is left live on the hardware with no
    automatic cleanup. Confirmed this exact 60s default already fired once
    tonight (on the install step). This is not paranoia, it's an observed
    failure mode.
    """
    _validate(freq_mhz, voltage_mv)
    return priv_run("cpu-oc-test", int(freq_mhz), int(voltage_mv), timeout=600)


def test_and_keep(freq_mhz, voltage_mv):
    """
    Runs `bc250-detect -f <freq> -v <voltage> -k` — same stepping/safety
    logic as test_setting(), but skips the tool's own atexit revert, so the
    setting stays live after the command exits, until the next reboot.
    NOT a boot-time service — survives until the next reboot only, not
    forever like make_permanent(). Separate zen-helper.sh verb
    (cpu-oc-test-keep), not a flag on the existing one, so there's no risk
    of accidentally changing the self-reverting test's own behavior.

    Same long-timeout reasoning as test_setting() applies here too — a
    SIGKILL from a timeout would be moot either way here since -k already
    means "don't revert," but the timeout still needs to be long enough
    for the tool's real stepping loop to actually finish and report a
    result, not get killed mid-probe before we know what it landed on.
    """
    _validate(freq_mhz, voltage_mv)
    return priv_run("cpu-oc-test-keep", int(freq_mhz), int(voltage_mv), timeout=600)


def make_permanent():
    """
    Installs whatever the MOST RECENT test_setting()/auto_tune() call
    confirmed and wrote to PERSISTENT_CONFIG_PATH — never fresh values of
    its own. Deliberately takes no arguments: there's no way to construct
    a valid config from a bare (freq, voltage) pair (see module docstring
    — the "scale" value only bc250-detect's own search can compute), so
    this can only ever install something that was just actually tested.
    Raises if nothing's been tested yet (see zen-helper.sh: dies if
    PERSISTENT_CONFIG_PATH doesn't exist).

    Read the module docstring before calling this from new code: the boot
    service this installs does ZERO re-validation on future boots — all
    the real safety happened in the test that produced this file, once,
    under today's conditions.
    """
    if not os.path.isfile(PERSISTENT_CONFIG_PATH):
        raise ValueError("no confirmed test result to install — run a test first (Low/Mid/High or Manual)")
    return priv_run("cpu-oc-install-permanent", timeout=60)


def remove_permanent():
    """
    Two separate steps, not one — confirmed necessary by reading
    uninstall_config()'s actual source: -u makes zero SMU calls, it only
    deletes the config file and systemd unit. Removing the boot-time
    registration does NOT touch whatever's live right now. So: remove the
    persistence first, then run the same, already-proven revert_to_stock()
    every other "undo" in this app uses, for a genuinely complete result.
    """
    out1 = priv_run("cpu-oc-remove-permanent", timeout=60)
    out2 = revert_to_stock()
    return f"{out1}\n--- live revert to stock ---\n{out2}"
