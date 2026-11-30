#!/usr/bin/env python3
"""
zen-fand — background daemon that reads the fan curve config written by
zen Control Center and continuously maps temperature -> PWM percent.

Installed to /usr/local/bin/zen-fand.py and run as its own systemd unit
(zen-fand.service) so fan control survives the GUI app being closed.
Runs as root (it's the only thing it does — see zen-helper.sh: it writes
to pwmN sysfs paths, nothing else).
"""
import glob
import json
import os
import re
import time

CONFIG_PATH = "/etc/zen-control-center/fan-curve.json"
POLL_SECONDS = 2
_enabled_written = set()
HWMON_ROOT = "/sys/class/hwmon"
FAN_CHIP_NAMES = ("nct6686", "nct6687", "nct6683")


def find_fan_chip_dir():
    for name_path in sorted(glob.glob(f"{HWMON_ROOT}/hwmon*/name")):
        try:
            with open(name_path) as fh:
                if fh.read().strip() in FAN_CHIP_NAMES:
                    return os.path.dirname(name_path)
        except OSError:
            continue
    return None


def resolve_pwm(pwm_path):
    """
    Re-points the saved pwm path at the fan chip's CURRENT hwmon directory
    (same pwmN channel). hwmonN numbers are assigned in driver-load order,
    so they differ between units and can shift across reboots; without
    this, a curve saved against one number could silently write to the
    wrong device after the numbers changed. Falls back to the saved path
    unchanged if the fan chip can't be found by name.
    """
    m = re.match(r"^(.*/hwmon\d+)/(pwm\d+)$", pwm_path or "")
    if not m:
        return pwm_path
    try:
        with open(m.group(1) + "/name") as fh:
            if fh.read().strip() in FAN_CHIP_NAMES:
                return pwm_path
    except OSError:
        pass
    chip = find_fan_chip_dir()
    return f"{chip}/{m.group(2)}" if chip else pwm_path


def read_sensors():
    result = {"cpu_tctl": None, "gpu_edge": None, "nvme": None}
    section = None
    try:
        import subprocess
        out = subprocess.run(["sensors", "-A"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return result
    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("k10temp"):
            section = "cpu"
        elif stripped.startswith("amdgpu"):
            section = "gpu"
        elif stripped.startswith("nvme"):
            section = "nvme"
        elif not stripped:
            section = None
        elif ":" in stripped:
            label, _, rest = stripped.partition(":")
            match = re.search(r"([+-]?\d+\.\d+)", rest)
            if not match:
                continue
            value = float(match.group(1))
            label = label.strip().lower()
            if section == "cpu" and "tctl" in label:
                result["cpu_tctl"] = value
            elif section == "gpu" and "edge" in label:
                result["gpu_edge"] = value
            elif section == "nvme" and ("composite" in label or "temp" in label):
                result["nvme"] = value
    return result


def interpolate(points, temp):
    """points: sorted [[temp, percent], ...]. Clamp outside the range, linear between."""
    if temp is None:
        return None
    if temp <= points[0][0]:
        return points[0][1]
    if temp >= points[-1][0]:
        return points[-1][1]
    for (t0, p0), (t1, p1) in zip(points, points[1:]):
        if t0 <= temp <= t1:
            if t1 == t0:
                return p1
            frac = (temp - t0) / (t1 - t0)
            return p0 + frac * (p1 - p0)
    return points[-1][1]


def write_pwm(pwm_path, percent):
    enable_path = pwm_path + "_enable"
    try:
        if pwm_path not in _enabled_written:
            with open(enable_path, "w") as fh:
                fh.write("1")
            _enabled_written.add(pwm_path)
        raw = max(0, min(255, round(percent / 100 * 255)))
        with open(pwm_path, "w") as fh:
            fh.write(str(raw))
    except OSError as exc:
        print(f"zen-fand: failed writing {pwm_path}: {exc}")


def load_config():
    try:
        with open(CONFIG_PATH) as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {}


def main():
    print("zen-fand starting, watching", CONFIG_PATH)
    while True:
        cfg = load_config()
        # cfg is ONE curve object directly ({"pwm":..., "sensor":..., "points":...}),
        # not a dict of several named curves — this board has one physical fan
        # header, not separate per-component fans.
        if cfg:
            sensor = cfg.get("sensor")
            pwm_path = resolve_pwm(cfg.get("pwm"))
            points = cfg.get("points")
            if sensor and pwm_path and points:
                temps = read_sensors()
                temp = temps.get(sensor)
                pct = interpolate(points, temp)
                if pct is not None:
                    write_pwm(pwm_path, pct)
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
