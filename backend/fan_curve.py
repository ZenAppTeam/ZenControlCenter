"""
Fan Curve tab.

Rewritten after real-world feedback: this board has ONE physical fan
header shared by both fans, not separate CPU/GPU/VRAM zones — the original
three-curve design was wrong on two counts, not just one. It also guessed
hwmon2 for the nct6686 chip; the real board showed it's hwmon0 (confirmed
in monitor.py:hwmon_summary() against actual sensor output). Neither
mistake was caught before because nothing had been tested on hardware yet
at the time.

Since the nct6686 chip exposes 8 PWM channels (pwm1-pwm8) but only one is
actually wired to this board's single fan header, which channel is real
can't be determined by reading anything — it has to be found by testing
each one and listening for the fan to actually respond. See
set_manual_pwm() below, which the UI's channel-discovery tool uses for
exactly that.

CONFIRMED_FAN_PWM: pwm2 confirmed real by ear on real hardware (set to
100%, fan audibly responded — pwm1, the "obvious" guess, did not). PWM
channel routing is a property of the physical board design, not something
that varies chip-to-chip the way CU yield or overclock headroom does, so
this should hold for every unit of this same board design — used as the
default for a first-time setup so discovery isn't mandatory every time,
while the discovery tool itself stays available (now de-emphasized in the
UI, not deleted) in case a future board revision changes the wiring.

Config shape (/etc/zen-control-center/fan-curve.json) — ONE curve, not a
named dict of several:
{"pwm": "/sys/class/hwmon/hwmon0/pwm3", "sensor": "cpu_tctl", "points": [[50,25],[70,45],[85,75],[90,100]]}
points are [temp_celsius, percent_0_to_100] pairs, ascending by temperature.
"""
import json
import os
import re
import subprocess
import sys
import tempfile

CONFIRMED_FAN_PWM_INDEX = 2


def confirmed_fan_pwm():
    """
    The confirmed fan channel (pwm2), on whichever hwmon directory the fan
    chip actually has on THIS unit. This used to be a fixed string
    ("/sys/class/hwmon/hwmon0/pwm2") — wrong on any unit where the chip
    isn't hwmon0 (confirmed on real hardware: hwmon1 on a second unit).
    The channel number is a property of the board design and does hold
    across units; the hwmonN directory number does not.
    """
    chip = monitor.find_fan_chip_dir() or f"{monitor.HWMON_ROOT}/hwmon0"
    return f"{chip}/pwm{CONFIRMED_FAN_PWM_INDEX}"


def current_pwm_path(pwm):
    """
    Maps a saved pwm path onto the fan chip's CURRENT hwmon directory,
    keeping the same pwmN channel. A curve saved earlier can carry a stale
    hwmonN number (another unit, or the numbers shifted since); this keeps
    the UI and saves pointing at the real fan chip. A path already on the
    fan chip, or one that can't be mapped, comes back unchanged.
    """
    m = re.match(r"^(.*/hwmon\d+)/(pwm\d+)$", pwm or "")
    if not m:
        return pwm
    try:
        with open(m.group(1) + "/name") as fh:
            if fh.read().strip() in monitor.FAN_CHIP_NAMES:
                return pwm
    except OSError:
        pass
    chip = monitor.find_fan_chip_dir()
    return f"{chip}/{m.group(2)}" if chip else pwm

from backend import monitor
from backend.privileged import run as priv_run

CONFIG_PATH = "/etc/zen-control-center/fan-curve.json"
_DAEMON_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "zen-fand.py")
if not os.path.exists(_DAEMON_SRC):
    _DAEMON_SRC = os.path.join(getattr(sys, "_MEIPASS", ""), "scripts", "zen-fand.py")

VALID_SENSORS = {"cpu_tctl", "gpu_edge", "nvme"}

# Shared between the desktop app and the Decky plugin — single source of
# truth so both offer the exact same 3 presets, not two independently
# hand-typed copies that could drift apart. Points are [temp_c, percent].
FAN_PRESETS = {
    "quiet": ("Quiet", [[40, 20], [70, 40], [85, 70], [95, 100]]),
    "balanced": ("Balanced", [[40, 30], [65, 50], [80, 75], [95, 100]]),
    "aggressive": ("Aggressive", [[40, 40], [60, 65], [75, 90], [90, 100]]),
}


def _daemon_process_running():
    """
    Checks the real process table directly (/proc) instead of shelling
    out to `systemctl is-active`. Real bug found on real hardware: the
    daemon was confirmed genuinely active for 45+ minutes via a plain
    terminal `systemctl status` check, yet this app kept reporting it as
    off — meaning the daemon itself was never the problem, only how its
    status was being read back. `systemctl is-active` depends on
    connecting through systemd's bus, which is exactly the kind of thing
    that's already bitten this project twice tonight in Decky's isolated
    plugin environment (a stripped-down process context, not a normal
    shell) — scanning /proc directly for the actual running process
    sidesteps that dependency entirely, checking at the kernel/process
    level instead of asking systemd about itself. Works identically
    regardless of which process (desktop app or Decky plugin) asks.

    Checks for an EXACT matching argument, not a loose substring search —
    a real false-positive found during testing: a substring check can
    match any process that merely mentions the filename anywhere in its
    command line for unrelated reasons (a debugging command, a grep, even
    this app's own build tooling), not just the actual running daemon.
    cmdline is NUL-separated real argv entries, so splitting on that and
    comparing one argument to the exact real path is precise.
    """
    try:
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as fh:
                    args = fh.read().split(b"\x00")
                if b"/usr/local/bin/zen-fand.py" in args:
                    return True
            except (OSError, ProcessLookupError):
                continue  # process exited between listdir() and open() — not a real error
    except OSError:
        return False
    return False


_DRIVER_ATTEMPTED = {"done": False}


def fan_chip_present():
    return monitor.find_fan_chip_dir() is not None


def ensure_driver(force=False):
    """Make sure the fan chip is visible; load its driver if not. Tries once
    per app session unless force=True (so a password prompt never repeats on
    its own). Returns {"present": bool, "attempted": bool, "message": str}."""
    if fan_chip_present():
        return {"present": True, "attempted": False, "message": "fan chip present"}
    if _DRIVER_ATTEMPTED["done"] and not force:
        return {"present": False, "attempted": False, "message": "already tried this session"}
    _DRIVER_ATTEMPTED["done"] = True
    try:
        out = priv_run("fan-driver-ensure", timeout=30)
        return {"present": fan_chip_present(), "attempted": True, "message": (out or "").strip()}
    except Exception as exc:  # noqa: BLE001 - surface the helper's own reason
        return {"present": False, "attempted": True, "message": str(exc)}


def read_state():
    curve = None
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as fh:
                curve = json.load(fh)
        except (OSError, json.JSONDecodeError):
            curve = None

    if isinstance(curve, dict) and curve.get("pwm"):
        curve["pwm"] = current_pwm_path(curve["pwm"])

    daemon_active = _daemon_process_running()

    return {
        "curve": curve,  # single curve object, or None if not yet configured
        "daemon_active": daemon_active,
        "available_hwmon": monitor.hwmon_summary(),
        "fan_chip_present": fan_chip_present(),
        "fan_driver_attempted": _DRIVER_ATTEMPTED["done"],
        "current_temps": monitor.temps(),
        "confirmed_pwm": confirmed_fan_pwm(),
        "custom_curve": read_custom(),
    }


def _validate_pwm_path(pwm):
    if not re.match(r"^/sys/class/hwmon/hwmon\d+/pwm\d+$", pwm or ""):
        raise ValueError(f"rejected pwm path '{pwm}'")


def _validate_curve(curve):
    if not curve:
        raise ValueError("no fan curve supplied")
    if curve.get("sensor") not in VALID_SENSORS:
        raise ValueError(f"unknown sensor '{curve.get('sensor')}'")
    _validate_pwm_path(curve.get("pwm", ""))
    points = curve.get("points") or []
    if len(points) < 2:
        raise ValueError("need at least two curve points")
    temps_seen = [p[0] for p in points]
    if temps_seen != sorted(temps_seen):
        raise ValueError("points must be sorted by ascending temperature")
    for t, pct in points:
        if not (0 <= pct <= 100):
            raise ValueError(f"percent {pct} out of 0-100 range")
    # NOTE: deliberately NOT enforcing monotonically-increasing percent here.
    # First version of this check hard-blocked that as an assumed mistake —
    # turned out to be a real, legitimate use: a deliberately "backwards"
    # curve (high % at low temp) as a quick way to audibly confirm the
    # daemon is actually alive and controlling the fan, since a normal
    # curve never gives you a loud fan at idle to listen for. Left as a
    # frontend-only heads-up instead (see app.js) — informational, not
    # blocking, so intentional test curves like that still save fine.


# The user's own saved curve (the 4th preset, "Custom"). Stored system-wide and
# world-readable so the desktop app and the Game Mode plugin (which runs as
# root with a different home) both see the same one. Written by the helper.
CUSTOM_PATH = "/var/lib/zen-safeguard/fan_custom.json"


def read_custom():
    """The saved Custom curve as {sensor, points}, or None if none saved."""
    try:
        with open(CUSTOM_PATH) as fh:
            data = json.load(fh)
        points = data.get("points")
        sensor = data.get("sensor", "cpu_tctl")
        if sensor in VALID_SENSORS and isinstance(points, list) and len(points) >= 2:
            return {"sensor": sensor, "points": points}
    except (OSError, ValueError, AttributeError):
        pass
    return None


def save_custom(curve):
    """Save {sensor, points} as the Custom preset (one privileged write)."""
    probe = {"sensor": (curve or {}).get("sensor"), "pwm": "/sys/class/hwmon/hwmon0/pwm1",
             "points": (curve or {}).get("points")}
    _validate_curve(probe)
    fd, staged = tempfile.mkstemp(prefix="zen-fan-custom-", suffix=".json")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump({"sensor": probe["sensor"], "points": probe["points"]}, fh)
        priv_run("fan-save-custom", staged)
    finally:
        try:
            os.unlink(staged)
        except OSError:
            pass


def apply_custom():
    custom = read_custom()
    if not custom:
        raise ValueError("no Custom curve saved yet — set up a curve in the desktop app and click \"Save as Custom\"")
    write_curve({"sensor": custom["sensor"], "pwm": confirmed_fan_pwm(), "points": custom["points"]})
    set_daemon_enabled(True)


def apply_preset(name):
    """Writes one of FAN_PRESETS and enables the daemon in one call — the
    quick-select path both the app and the plugin use, sharing the exact
    same preset definitions above rather than two hand-typed copies."""
    if name == "custom":
        return apply_custom()
    if name not in FAN_PRESETS:
        raise ValueError(f"unknown preset '{name}' — must be one of {sorted(FAN_PRESETS)}")
    _, points = FAN_PRESETS[name]
    write_curve({"sensor": "cpu_tctl", "pwm": confirmed_fan_pwm(), "points": points})
    set_daemon_enabled(True)


def write_curve(curve):
    _validate_curve(curve)
    fd, staged_path = tempfile.mkstemp(prefix="zen-fan-curve-", suffix=".json")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(curve, fh, indent=2)
        priv_run("fan-write-curve", staged_path)
    finally:
        try:
            os.unlink(staged_path)
        except OSError:
            pass


def set_daemon_enabled(enable: bool):
    if enable:
        if not os.path.exists(_DAEMON_SRC):
            raise RuntimeError(f"bundled fan daemon script missing: {_DAEMON_SRC}")
        priv_run("fan-daemon-install", _DAEMON_SRC)
    else:
        priv_run("fan-daemon-disable")


def set_manual_pwm(pwm_id, percent):
    """
    One-shot manual PWM write. Two roles:
      1. The curve editor's 'test this point' button.
      2. The channel-discovery tool — set a candidate channel to 100%,
         listen for the fan to actually respond, set it back to a safe
         default (~40%) if it wasn't the right one, repeat for the next
         channel. This is the only way to find which of the 8 exposed
         channels is real on a board with one physical fan header — no
         way to determine that by reading anything, has to be tested.
    """
    _validate_pwm_path(pwm_id)
    if not (0 <= percent <= 100):
        raise ValueError("percent must be 0-100")
    raw = round(percent / 100 * 255)
    priv_run("fan-pwm-manual", pwm_id, raw)


def detect_pwms():
    return monitor.hwmon_summary()
