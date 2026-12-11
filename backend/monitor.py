"""
Monitor tab — entirely read-only, no privilege required.

Sources (all documented in BC250_Master_Build_Document.md):
  - `sensors` output for temps
  - /sys/class/drm/card{0,1}/device/pp_dpm_sclk for GPU clock (card index varies by board)
  - `nproc` for CPU thread count (12 = 6c stock, 14 = 7c, 16 = 8c unlocked)
  - `systemctl status cyan-skillfish-governor-smu` for governor state
  - `rpm-ostree status` for confirming stock bazzite-deck:stable vs a drifted `testing` channel
"""
import glob
import os
import re
import subprocess
import sys
import time


def _external_env():
    """
    PyInstaller's own documented fix for exactly the bug found on real
    hardware: the bootloader prepends its bundle temp dir to
    LD_LIBRARY_PATH so our OWN bundled Python C-extensions find their
    bundled libraries — but subprocess.run() inherits that same
    environment by default, so a real system command we spawn (systemctl,
    rpm-ostree) can pick up OUR bundled, older libcrypto.so.3 instead of
    its own system library, and crash on a missing symbol version
    (confirmed real error: "version `OPENSSL_3.4.0' not found"). Restores
    the pre-bootloader value PyInstaller saves for exactly this purpose,
    per https://pyinstaller.org/en/stable/runtime-information.html — only
    relevant when actually running frozen (LD_LIBRARY_PATH_ORIG won't
    exist otherwise, e.g. running from source in dev).
    """
    env = dict(os.environ)
    lp_key = "LD_LIBRARY_PATH"
    lp_orig = env.get(lp_key + "_ORIG")
    if lp_orig is not None:
        env[lp_key] = lp_orig
    else:
        env.pop(lp_key, None)
    return env


def _run(cmd, timeout=5):
    """
    Real bug found on real hardware: a packaged binary launched from a
    desktop icon can have a more limited PATH than an interactive
    terminal session. rpm-ostree and systemctl worked correctly every
    single time this was run from source in a terminal all session —
    they only came back empty (reported to the user as "unknown") once
    launched as the packaged app via its desktop entry, while sensor
    reads (used for the actual gauges) kept working fine, meaning this
    is specific to these commands, not a broad PATH failure. The actual
    root cause, confirmed via real diagnostic output added below: a
    PyInstaller LD_LIBRARY_PATH bootloader interaction (see
    _external_env() above), not a PATH/FileNotFoundError issue at all —
    kept the absolute-path retry below too since it's a real, separate
    robustness improvement regardless. Logs exactly why to stderr instead
    of silently returning nothing with no trace of what went wrong —
    visible by launching the binary from a terminal instead of the
    desktop icon.
    """
    env = _external_env()
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        if result.returncode != 0 and result.stderr:
            print(f"zen Control Center: '{' '.join(cmd)}' exited {result.returncode}: {result.stderr.strip()[:200]}", file=sys.stderr)
        return result.stdout.strip()
    except FileNotFoundError:
        abs_path = f"/usr/bin/{cmd[0]}"
        if cmd[0] != abs_path and os.path.exists(abs_path):
            try:
                result = subprocess.run([abs_path, *cmd[1:]], capture_output=True, text=True, timeout=timeout, env=env)
                return result.stdout.strip()
            except (FileNotFoundError, subprocess.TimeoutExpired):
                pass
        print(f"zen Control Center: '{cmd[0]}' not found on PATH and not at {abs_path}", file=sys.stderr)
        return ""
    except subprocess.TimeoutExpired:
        print(f"zen Control Center: '{' '.join(cmd)}' timed out after {timeout}s", file=sys.stderr)
        return ""


def _find_gpu_card():
    """Try card1 first (matches this board in prior testing), fall back to card0."""
    for card in ("card1", "card0"):
        path = f"/sys/class/drm/{card}/device/pp_dpm_sclk"
        try:
            with open(path) as fh:
                if fh.read().strip():
                    return path
        except OSError:
            continue
    return None


def _find_gpu_busy_percent_path():
    """Same card1-then-card0 discovery pattern as _find_gpu_card(), for the
    separate gpu_busy_percent sysfs file (GPU load %, not clock)."""
    for card in ("card1", "card0"):
        path = f"/sys/class/drm/{card}/device/gpu_busy_percent"
        if os.path.exists(path):
            return path
    return None


_cpu_load_state = {"prev_idle": None, "prev_total": None}


def cpu_load_percent():
    """
    Overall CPU load % across all threads, from /proc/stat — a universal
    Linux mechanism, no AMD-specific driver needed (unlike cpu_power_watts,
    which depends on hardware this chip may not support at all). Computed
    as a delta between two calls, same reasoning as the power function:
    the very first call after startup returns None, not a wrong number.
    """
    try:
        with open("/proc/stat") as fh:
            line = fh.readline()
    except OSError:
        return None
    parts = line.split()
    if not parts or parts[0] != "cpu":
        return None
    values = [int(v) for v in parts[1:]]
    idle = values[3] + (values[4] if len(values) > 4 else 0)  # idle + iowait
    total = sum(values)

    prev_idle, prev_total = _cpu_load_state["prev_idle"], _cpu_load_state["prev_total"]
    _cpu_load_state["prev_idle"], _cpu_load_state["prev_total"] = idle, total
    if prev_idle is None or prev_total is None:
        return None
    d_total = total - prev_total
    d_idle = idle - prev_idle
    if d_total <= 0:
        return None
    return round(max(0.0, min(100.0, (1 - d_idle / d_total) * 100)), 1)


_fdinfo = None
_gpu_load_source = {"name": None}


def gpu_load_percent():
    """
    Real GPU busy %, from the first source that gives a believable number:
      1. gpu_busy_percent (older kernels),
      2. per-process DRM fdinfo engine time (what nvtop/amdgpu_top use). This
         is the one that works on kernel 7.x with the 8-core unlock, where
         gpu_busy_percent answers 'Operation not supported'.
    Only a number from 0 to 100 is trusted. Otherwise None, and the UI shows
    a dash, never a made-up figure.
    """
    global _fdinfo
    path = _find_gpu_busy_percent_path()
    if path:
        try:
            with open(path) as fh:
                v = float(fh.read().strip())
            if 0.0 <= v <= 100.0:
                _gpu_load_source["name"] = "gpu_busy_percent"
                return v
        except (OSError, ValueError):
            pass
    try:
        if _fdinfo is None:
            from backend.gpu_fdinfo import FdinfoSampler
            _fdinfo = FdinfoSampler()
        v = _fdinfo.busy_percent()
    except Exception:
        v = None
    _gpu_load_source["name"] = "fdinfo" if v is not None else None
    return v


_cu_cache = {"t": 0.0, "v": None}


CU_COUNT_FILE = "/var/lib/zen-safeguard/cu_count"
CU_MANAGER_GLOB = "/usr/local/share/zen-tools/*cu-live-manager*.sh"


def compute_unit_count():
    """Active GPU compute units, readable without root.

    Source 1 (authoritative): the count the privileged helper recorded from
    the live CU manager's own status (cu-count-refresh, run at boot and from
    the card's refresh). The live manager re-routes dispatch through registers,
    so it is the only source that sees the real number.
    Source 2: the kernel's KFD topology (simd_count / simd_per_cu). It reports
    the BOOT-time CU map (24 on a stock map even when 38 are running), so it
    is used only when no CU manager is installed on the unit.
    None when neither is available: the UI shows a dash."""
    import time
    now = time.time()
    if now - _cu_cache["t"] < 10:
        return _cu_cache["v"]
    value = None
    try:
        with open(CU_COUNT_FILE) as fh:
            v = int(fh.read().strip())
        if 1 <= v <= 40:
            value = v
    except (OSError, ValueError):
        pass
    if value is None and not glob.glob(CU_MANAGER_GLOB):
        for props in sorted(glob.glob("/sys/class/kfd/kfd/topology/nodes/*/properties")):
            try:
                with open(props) as fh:
                    kv = dict(line.split(None, 1) for line in fh.read().splitlines() if " " in line)
                simd = int(kv.get("simd_count", "0").strip())
                per_cu = int(kv.get("simd_per_cu", "0").strip())
                if simd > 0 and per_cu > 0:
                    value = simd // per_cu
                    break
            except (OSError, ValueError):
                continue
    _cu_cache.update(t=now, v=value)
    return value


def refresh_cu_count():
    """Ask the helper to re-read the live CU count (one privileged call)."""
    from backend.privileged import run as priv_run
    out = priv_run("cu-count-refresh", timeout=90)
    _cu_cache["t"] = 0.0
    return out.strip()


def gpu_clock_mhz():
    path = _find_gpu_card()
    if not path:
        return None
    try:
        with open(path) as fh:
            content = fh.read()
    except OSError:
        return None
    # pp_dpm_sclk lines look like: "0: 200Mhz *" — the starred line is active.
    for line in content.splitlines():
        if "*" in line:
            match = re.search(r"(\d+)\s*Mhz", line, re.IGNORECASE)
            if match:
                return int(match.group(1))
    return None


def gpu_clock_direct_mhz():
    """The GPU's real clock from the amdgpu hwmon freq1_input (Hz), the same
    field MangoHud and Steam's overlay read. With the governor's fix-freq on it
    carries the true SMU-read clock on 8-core units. Without it the field holds
    a garbage value (single or double digits), which the range check rejects,
    so callers fall back to the voltage estimate. 350-2300 MHz is the range
    this board's GPU can run in; anything outside is not a clock reading."""
    for card in ("card1", "card0"):
        for hw in sorted(glob.glob(f"/sys/class/drm/{card}/device/hwmon/hwmon*")):
            try:
                with open(os.path.join(hw, "name")) as fh:
                    if fh.read().strip() != "amdgpu":
                        continue
                with open(os.path.join(hw, "freq1_input")) as fh:
                    mhz = int(fh.read().strip()) / 1_000_000
            except (OSError, ValueError):
                continue
            if 350 <= mhz <= 2300:
                return round(mhz)
    return None


def gpu_power_watts():
    """
    PPT (power draw) from the amdgpu chip. A real, working signal even
    though the GPU clock itself can't currently be trusted on 8-core-unlocked
    boards — confirmed dead ends on real hardware: pp_dpm_sclk, `umr
    --clock-scan` (same broken value — goes through the same path), and
    vddgfx (stayed pinned at one voltage under load, didn't step with
    frequency). Power draw, unlike those, visibly responds to GPU load.
    Returns (instant_w, avg_w) or (None, None).

    NOTE: on an APU, this PPT reading may reflect total package power
    (CPU+GPU combined on the shared die), not GPU-exclusive — not
    confirmed either way. Worth keeping in mind if CPU Power (below) and
    this ever seem to double-count under combined CPU+GPU load.
    """
    out = _run(["sensors", "-A", "amdgpu-pci-0100"])
    if not out:
        out = _run(["sensors", "-A"])
    m = re.search(r"PPT:\s*([\d.]+)\s*W\s*\(avg\s*=\s*([\d.]+)\s*W\)", out)
    if m:
        return float(m.group(1)), float(m.group(2))
    return None, None


_cpu_energy_state = {"prev_uj": None, "prev_time": None}


def cpu_power_watts():
    """
    CPU package power via the amd_energy hwmon driver's energy1_input
    (cumulative microjoules) — computed as an average over the elapsed
    time since the last call, matching how the GPU's own "avg" reading
    works conceptually.

    UNVALIDATED against real hardware — unlike every other sensor read in
    this file, which was checked against real captured `sensors -A`
    output before being trusted. This one hasn't been confirmed yet: the
    amd_energy driver may or may not be loaded on this board's kernel,
    and even if it is, the actual reading hasn't been sanity-checked
    against a known load. Treat the first real result with the same
    "does this look plausible" scrutiny given to every other new sensor
    tonight, not as trusted just because it returned a number.

    Returns a value only once two calls have happened with genuine time
    between them (the app's own periodic polling provides this
    naturally) — the very first call after startup returns None, not a
    wrong answer. Returns None entirely if amd_energy isn't present.
    """
    energy_path = None
    for name_path in glob.glob("/sys/class/hwmon/hwmon*/name"):
        try:
            with open(name_path) as fh:
                if fh.read().strip() == "amd_energy":
                    energy_path = name_path.replace("/name", "/energy1_input")
                    break
        except OSError:
            continue
    if not energy_path:
        return None
    try:
        with open(energy_path) as fh:
            uj = int(fh.read().strip())
    except (OSError, ValueError):
        return None

    now = time.monotonic()
    prev_uj, prev_time = _cpu_energy_state["prev_uj"], _cpu_energy_state["prev_time"]
    _cpu_energy_state["prev_uj"] = uj
    _cpu_energy_state["prev_time"] = now
    if prev_uj is None or prev_time is None:
        return None
    dt = now - prev_time
    if dt <= 0:
        return None
    watts = (uj - prev_uj) / 1_000_000 / dt
    if watts < 0:  # counter wraparound between reads — discard, not a real negative power draw
        return None
    return round(watts, 1)


def gpu_voltage_mv():
    """vddgfx (GPU core voltage) — confirmed on real hardware to track load:
    787mV at idle (menu) vs 918mV running Cyberpunk. vddnb and instant PPT
    were both tested and did NOT reliably track load in the same comparison
    (vddnb stayed flat, PPT barely moved) — only vddgfx is used for clock
    inference below.

    Confirmed on real hardware (extended overclock testing): lm_sensors
    switches its own display unit from "mV" to "V" once vddgfx crosses
    1.0V — e.g. "1.04 V" instead of "1040.00 mV". The original regex only
    ever matched the "mV" suffix, so it silently stopped matching entirely
    for the whole stretch voltage stayed above 1.0V — looked exactly like
    a sensor read failure (voltage_mv going None), but was actually a
    parsing gap. This matters for any curve whose top points approach or
    exceed 1.0V, which includes Mild's own 1000mV point and every higher
    tier — not an edge case, a real gap in the normal overclocked range.
    """
    out = _run(["sensors", "-A", "amdgpu-pci-0100"])
    if not out:
        out = _run(["sensors", "-A"])
    m = re.search(r"vddgfx:\s*([\d.]+)\s*(m?V)\b", out)
    if not m:
        return None
    value = float(m.group(1))
    if m.group(2) == "V":  # not "mV" — lm_sensors switched units above 1.0V
        value *= 1000
    return value


def estimate_gpu_clock_mhz(voltage_mv):
    """
    Infer the GPU's actual clock by reverse-matching live vddgfx against the
    governor's own safe-points table (voltage -> frequency), since direct
    clock reporting (pp_dpm_sclk, umr --clock-scan) is confirmed broken on
    8-core-unlocked boards. Validated on real hardware: 787mV matches the
    1000MHz table point (== the board's configured frequency-range floor);
    918mV under Cyberpunk interpolates to ~1636MHz, between the table's
    1600MHz/910mV and 1700MHz/920mV points (a plausible gaming clock).
    Further confirmed against the Mild GPU overclock preset (2000MHz cap):
    under load, the estimate climbed and topped out right at the 2000MHz
    ceiling rather than drifting past it or reading nonsense — exactly the
    behavior expected if this is tracking real voltage, not noise.
    This is an ESTIMATE derived from voltage, not direct telemetry — the
    governor could technically run off-curve, though it has no reason to.
    Returns None if no safe-points table or voltage reading is available.
    """
    if voltage_mv is None:
        return None
    try:
        from backend import gpu_tuner
        points = gpu_tuner.read_config().get("safe_points") or []
    except Exception:
        return None
    if len(points) < 2:
        return None
    points = sorted(points, key=lambda p: p["voltage"])
    if voltage_mv <= points[0]["voltage"]:
        return points[0]["frequency"]
    if voltage_mv >= points[-1]["voltage"]:
        return points[-1]["frequency"]
    for p0, p1 in zip(points, points[1:]):
        if p0["voltage"] <= voltage_mv <= p1["voltage"]:
            if p1["voltage"] == p0["voltage"]:
                return p1["frequency"]
            frac = (voltage_mv - p0["voltage"]) / (p1["voltage"] - p0["voltage"])
            return round(p0["frequency"] + frac * (p1["frequency"] - p0["frequency"]))
    return None


def temps():
    """Parse `sensors -A` for the handful of readings this board exposes."""
    out = _run(["sensors", "-A"])
    result = {"cpu_tctl": None, "gpu_edge": None, "nvme": None}
    section = None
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


def cpu_cores_label(threads):
    """"7 cores / 14 threads" for any unlock level (the BC-250 CPU has 2 threads
    per core, so cores = threads / 2). Odd or missing counts fall back to the
    raw thread count rather than guessing."""
    if not threads:
        return "unknown"
    if threads % 2 == 0:
        return f"{threads // 2} cores / {threads} threads"
    return f"{threads} threads"


def cpu_thread_count():
    out = _run(["nproc"])
    try:
        return int(out)
    except ValueError:
        return None


HWMON_ROOT = "/sys/class/hwmon"
# Super I/O chip names the fan tachometer/PWM channels live on for this
# board design (nct6686 is what the in-kernel driver reports; nct6687 is
# the community driver Bazzite ships; nct6683 is the older read-only one).
FAN_CHIP_NAMES = ("nct6686", "nct6687", "nct6683")


def find_fan_chip_dir():
    """
    Finds the fan chip's hwmon directory BY NAME, not by number. Real bug
    found on real hardware: this originally hardcoded hwmon0, which is the
    fan chip on the first board tested — but a second unit of the same
    board design numbered it hwmon1, so the Monitor tab's fan speed read
    nothing and the fan presets pointed at a channel that wasn't the
    fan. hwmonN numbers are assigned in driver-load order, so they can
    differ between units and can even shift across reboots; the chip's
    own name does not. Returns None if no known fan chip is present.
    """
    for name_path in sorted(glob.glob(f"{HWMON_ROOT}/hwmon*/name")):
        try:
            with open(name_path) as fh:
                if fh.read().strip() in FAN_CHIP_NAMES:
                    return os.path.dirname(name_path)
        except OSError:
            continue
    return None


def fan_rpm():
    """
    Real fan speed (RPM). Deliberately NOT parsed from `sensors -A`'s
    generic "CPU Fan"/"Pump Fan" labels — those are cosmetic names from the
    chip's config, unrelated to which channel is actually wired on this
    board (same lesson as PWM: confirmed by ear that pwm2 is the real
    channel, not pwm1's "CPU" label). Super I/O chips like this one
    conventionally pair fanN_input with pwmN by matching index, so
    fan2_input should be the tachometer for the same physical fan pwm2
    drives — consistent with real captured data: "Pump Fan" (whichever
    fanN that cosmetic label happens to map to) was the only nonzero
    reading (1138 RPM) while "CPU Fan" sat at 0. Not independently
    reconfirmed against fan2_input specifically on real hardware yet.
    Returns None if the path doesn't exist (e.g. a different board numbers
    its channels differently).
    """
    # Falls back to the old hwmon0 assumption only if no named fan chip
    # is found, so behavior on an unusual system is unchanged, not worse.
    chip = find_fan_chip_dir() or f"{HWMON_ROOT}/hwmon0"
    path = f"{chip}/fan2_input"
    try:
        with open(path) as fh:
            return int(fh.read().strip())
    except (OSError, ValueError):
        return None


def cpu_freq_mhz():
    """
    Per-core current CPU frequency, from /proc/cpuinfo's "cpu MHz" field.
    This is bc250_smu_oc's OWN documented monitoring method — its README
    says exactly this: 'To monitor effective CPU clocks (useful for
    detecting clock stretching): watch -n 1 "cat /proc/cpuinfo | grep MHz"'.
    Clock stretching is the CPU silently running slower than requested
    under thermal/power stress while still reporting the higher target
    elsewhere — /proc/cpuinfo's MHz field is real hardware-counter-derived
    (APERF/MPERF), a structurally different and more trustworthy mechanism
    than GPU's pp_dpm_sclk (a simple driver-side lookup table, which is
    exactly why that one turned out broken). Not yet personally confirmed
    against a live overclock test on this specific board — but this is a
    sourced, author-endorsed method, not a guess the way the GPU attempt was.
    Returns (list_of_per_core_mhz, max_mhz) or (None, None).
    """
    try:
        with open("/proc/cpuinfo") as fh:
            text = fh.read()
    except OSError:
        return None, None
    freqs = [float(m) for m in re.findall(r"cpu MHz\s*:\s*([\d.]+)", text)]
    if not freqs:
        return None, None
    return freqs, max(freqs)


def governor_status():
    """
    Bare `systemctl is-active` alone can't tell a genuine crash loop apart
    from a normal, brief restart — both report "activating". First attempt
    at fixing this checked systemd's Result property, but real hardware
    testing showed that's more volatile than assumed: `systemctl status`
    showed "(Result: exit-code)" in its summary line, but querying
    --property=Result a moment later returned "success" — it appears to
    reset at the start of each new restart attempt, before failing again
    moments later, making it an unreliable point-in-time signal.

    Better signal: SubState. The literal "(auto-restart)" annotation
    `systemctl status` shows isn't just cosmetic text — it's systemd's own
    distinct SubState value for a unit waiting to automatically restart
    after a Restart= failure, separate from the states used during a
    normal, externally-requested restart (which is what our own
    gpu-write-config verb triggers via `systemctl restart`). That external
    trigger doesn't produce "auto-restart" SubState at all, so seeing it
    is a clean, unambiguous signal of a genuine crash loop.
    """
    active = _run(["systemctl", "is-active", "cyan-skillfish-governor-smu"])
    if active == "active":
        return "active"
    substate = _run(["systemctl", "show", "cyan-skillfish-governor-smu", "--property=SubState", "--value"])
    if substate == "auto-restart":
        return "failed"
    return active or "unknown"


def os_channel():
    """Update channel of the BOOTED image: 'stable', 'testing', the raw tag
    (e.g. 'latest', 'unstable', '43.20260101'), or 'unknown'. Works for any
    Bazzite variant (bazzite, bazzite-deck, bazzite-gnome, ...), not just
    bazzite-deck."""
    import json as _json
    # Primary source: the image's own metadata file. Plain file read, so it
    # works even when the rpm-ostree daemon is down or broken.
    try:
        with open("/usr/share/ublue-os/image-info.json") as fh:
            info = _json.load(fh)
        tag = str(info.get("image-tag") or "").strip()
        if tag:
            low = tag.lower()
            if low.startswith("stable"):
                return "stable"
            if low.startswith("testing"):
                return "testing"
            return tag[:24]
    except (OSError, ValueError):
        pass
    out = _run(["rpm-ostree", "status", "--json"])
    try:
        deps = _json.loads(out).get("deployments", [])
        booted = next((d for d in deps if d.get("booted")), deps[0] if deps else {})
        ref = booted.get("container-image-reference") or booted.get("origin") or ""
        tag = ref.rsplit(":", 1)[-1].strip() if ":" in ref else ""
        if tag:
            low = tag.lower()
            if low.startswith("stable"):
                return "stable"
            if low.startswith("testing"):
                return "testing"
            return tag[:24]
    except (ValueError, StopIteration, AttributeError):
        pass
    out = _run(["rpm-ostree", "status"])
    for line in out.splitlines():
        if "docker://" in line or "ostree-image" in line or "ostree-unverified" in line:
            tag = line.strip().rsplit(":", 1)[-1].strip()
            if tag.lower().startswith("stable"):
                return "stable"
            if tag.lower().startswith("testing"):
                return "testing"
            if tag:
                return tag[:24]
    return "unknown"


def hwmon_summary():
    """List detected hwmon chips so the fan-curve tab can offer them."""
    chips = []
    for name_path in glob.glob("/sys/class/hwmon/hwmon*/name"):
        try:
            with open(name_path) as fh:
                chip_name = fh.read().strip()
        except OSError:
            continue
        hwmon_dir = name_path.rsplit("/", 1)[0]
        pwms = sorted(glob.glob(f"{hwmon_dir}/pwm[0-9]*"))
        pwms = [p for p in pwms if not p.endswith("_enable") and "_mode" not in p and "_freq" not in p]
        if pwms:
            chips.append({"chip": chip_name, "hwmon_dir": hwmon_dir, "pwms": pwms})
    return chips


def gpu_clock_fix_applied():
    """Check the governor's own fix-freq toggle for the 8-core-unlock clock-reporting defect."""
    try:
        from backend import gpu_tuner
        return bool(gpu_tuner.read_config().get("fix_freq"))
    except Exception:
        return False


def gpu_metrics_fix_applied():
    """Check the governor's fix-metrics toggle — gpu_load_percent() reads
    the exact same underlying value this patches. Without it active, GPU
    Load can show the same broken/inflated numbers confirmed on real
    hardware (655%) before this app's own fix-metrics investigation."""
    try:
        from backend import gpu_tuner
        return bool(gpu_tuner.read_config().get("fix_metrics"))
    except Exception:
        return False


def _apu_load(cpu_load, gpu_load):
    """Combines CPU + GPU load into one number. Deliberately robust to
    either being unavailable — real gap found after shipping the combined
    gauge: originally required BOTH to be non-None, meaning the gauge
    showed nothing at all if just one source was ever unavailable (e.g.
    gpu_busy_percent missing on a specific board), even though the other
    was working fine. Averages whichever are actually present; only None
    if neither is."""
    values = [v for v in (cpu_load, gpu_load) if v is not None]
    if not values:
        return None
    return round(sum(values) / len(values), 1)


def snapshot():
    cores = cpu_thread_count()
    fix_applied = gpu_clock_fix_applied()
    power_w, power_avg_w = gpu_power_watts()
    voltage_mv = gpu_voltage_mv()
    direct_clock = gpu_clock_direct_mhz()
    estimated_clock = direct_clock if direct_clock is not None else estimate_gpu_clock_mhz(voltage_mv)
    clock_source = "measured" if direct_clock is not None else ("estimated" if estimated_clock is not None else None)
    cpu_freqs, cpu_freq_max = cpu_freq_mhz()
    _cpu_load = cpu_load_percent()
    _gpu_load = gpu_load_percent()
    return {
        "temps": temps(),
        "gpu_clock_mhz": gpu_clock_mhz(),
        "gpu_voltage_mv": voltage_mv,
        "gpu_clock_estimated_mhz": estimated_clock,  # name kept for the UIs: measured when available, else the estimate
        "gpu_clock_source": clock_source,
        "gpu_power_w": power_w,
        "gpu_power_avg_w": power_avg_w,
        "cpu_power_w": cpu_power_watts(),
        "cpu_load_pct": _cpu_load,
        "gpu_load_pct": _gpu_load,
        "apu_load_pct": _apu_load(_cpu_load, _gpu_load),
        "fan_rpm": fan_rpm(),
        "cpu_freq_mhz_per_core": cpu_freqs,
        "cpu_freq_mhz_max": cpu_freq_max,
        "cu_count": compute_unit_count(),
        "cpu_threads": cores,
        "cpu_cores_label": cpu_cores_label(cores),
        # Owner's manual / build doc: the 8-core unlock (either method) carries a
        # known GPU clock *reporting* defect — pp_dpm_sclk under-reports (their
        # example: "15 MHz instead of 1500 MHz"). Actual GPU performance is
        # unaffected; only the displayed number is wrong. There's a real,
        # governor-level fix for this (fix-freq in gpu_tuner.py) — only show
        # the caveat if that fix hasn't been applied yet.
        "gpu_clock_reporting_unreliable": bool(cores and cores > 12) and clock_source != "measured",  # any unlock beyond 6 cores, not just the full 8
        "gpu_clock_fix_applied": fix_applied,
        "gpu_load_reporting_unreliable": _gpu_load is None,
        "gpu_load_source": _gpu_load_source["name"],
        "gpu_metrics_fix_on": gpu_metrics_fix_applied(),
        "governor_status": governor_status(),
        "os_channel": os_channel(),
        "hwmon_chips": hwmon_summary(),
    }
