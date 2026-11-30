"""
GPU Tuner tab — drag-point V/F curve editor backend, plus (new) full
frequency-range control and every other governor setting via a generic
"advanced fields" schema, plus real community-sourced overclock presets.

Rewritten after seeing a real /etc/cyan-skillfish-governor-smu/config.toml
from a running board. Key facts baked in below:

1. There is NO `card = "..."` field anywhere in the real config — dropped.
2. All edits are TARGETED, surgical text edits (never a full-file
   regenerate) — see _replace_scalar_in_section / _replace_bool_in_section /
   _replace_string_in_section. Comments and unrecognized sections are
   preserved byte-for-byte. A full template is only used when no config
   file exists yet.
3. `fix-freq` under [gpu-usage] does NOT fix the GPU-clock-reporting defect
   on 8-core-unlocked boards — verified empirically (journalctl, D-Bus
   introspection, umr --clock-scan, before/after pp_dpm_sclk). It's kept as
   an editable field because it's still a legitimate governor feature, just
   not a display fix. See ADVANCED_FIELDS docstring for the rest of the
   settings this now exposes.
4. `fix-metrics` under [gpu-usage] CAN CRASH-LOOP THE GOVERNOR after 8-core
   unlock — confirmed on real hardware, ROOT CAUSE CONFIRMED AND RESOLVED
   (2026-09-16). It works by mount --bind-ing a patched metrics file over
   the real gpu_metrics sysfs path; after enabling 8-core unlock, that
   mount attempt can fail ("No such file or directory" / exit status 32)
   on every startup, crash-looping the whole governor process. CONFIRMED
   FIX: a full cold power-off/power-on (not a warm `systemctl reboot`)
   resolves this completely — matches the already-known precedent that
   8-core unlock itself needs "one extra automatic power cycle" after a
   full power-off to fully apply, implying some SMU/GPU firmware state
   doesn't fully reset on a warm restart alone. Tested directly: after a
   genuine cold boot with 8 cores still unlocked and nothing else changed,
   fix-metrics=true came up clean and MangoHud showed a correct percentage
   in-game. If this crash-loops, try a full cold boot before assuming
   fix-metrics=false is the only option. DEFAULTS["fix_metrics"] below is
   only a fallback used by read_config() when parsing a file that's
   missing the field entirely — it is NEVER written by any preset or reset
   function (presets only ever touch freq_min/freq_max/safe_points), so a
   manual or Advanced-Mode fix-metrics change is stable and won't silently
   revert just from clicking a preset again.
4. GPU core voltage (vddgfx) DOES reliably track load — confirmed on real
   hardware (787mV idle vs 918mV under Cyberpunk). Used by
   monitor.py:estimate_gpu_clock_mhz() for a clock estimate.
5. `fix-freq` under [gpu-usage] CAN ALSO CRASH-LOOP THE GOVERNOR — confirmed
   on real hardware, same failure class as fix-metrics (point 4 above):
   both patch a sysfs file via mount --bind (/dev/shm/patched_freq_metrics
   onto a hwmonN/freq1_input path for fix-freq, vs. patched_gpu_metrics
   onto gpu_metrics for fix-metrics), and both failed identically on this
   board ("No such file or directory" at mount time, exit status 32),
   crash-looping until disabled. Unlike fix-metrics, which at least fixes a
   real MangoHud display bug when it works, fix-freq has ZERO confirmed
   benefit even when it doesn't crash — already established in point 3
   above that it does not fix the broken clock display. There is no
   scenario where enabling fix-freq is worth the risk on this board; the
   UI's fix-freq toggle warns about this directly now, not just "doesn't
   help."

Hard voltage caps (enforced in _validate, not just UI advice): community
docs (elektricm.github.io/amd-bc250-docs/bios/overclocking) give two
slightly different GPU voltage ceilings in different sections of the same
page — 1129mV described as the stock kernel's hard OD_RANGE limit, but a
separately-stated "absolute maximum: 1100mV (high risk)" in its voltage-
tuning section. This app enforces the more conservative 1100mV as a hard
backend cap, not just a suggestion — same discipline as everywhere else in
this codebase: a value the app itself will refuse to write, regardless of
what's typed into any field, advanced mode included. Floor is 700mV — the
same docs state going below that locks the GPU back to 1500MHz stock.

Preset sourcing:
  - FACTORY_BASELINE_SAFE_POINTS: captured verbatim from a real running board.
  - DOCUMENTED_PRESET_SAFE_POINTS: the "+20/+30mV bump" table from
    BC250_Master_Build_Document.md, Phase 5 Step 6 (a recovery table for
    boards showing artifacts at their binned CU count, not an overclock).
  - CONSERVATIVE_AIR / TESTED_AIR / GOOD_AIR presets: real,
    community-tested tiered safe points from the same elektricm docs page
    (not invented) — see each preset function's docstring for the exact
    source numbers and cooling tier they're rated for.
"""
import os
import re
import tempfile

from backend.privileged import run as priv_run

CONFIG_PATH = "/etc/cyan-skillfish-governor-smu/config.toml"

# Hard caps — enforced in _validate(), not just UI suggestion.
GPU_VOLTAGE_HARD_MIN_MV = 700   # below this, GPU locks back to 1500MHz stock (documented)
GPU_VOLTAGE_HARD_MAX_MV = 1100  # the more conservative of two documented ceilings (1100 vs 1129) — see module docstring

# Captured verbatim from a real board's config.toml.
FACTORY_BASELINE_SAFE_POINTS = [
    {"frequency": 500, "voltage": 700},
    {"frequency": 1000, "voltage": 800},
    {"frequency": 1175, "voltage": 850},
    {"frequency": 1500, "voltage": 900},
    {"frequency": 1600, "voltage": 910},
    {"frequency": 1700, "voltage": 920},
    {"frequency": 1850, "voltage": 930},
    {"frequency": 2000, "voltage": 960},
]
# Stock = the true factory GPU clock: 1500MHz (below the curve's lowest tier the
# GPU is documented to fall back to 1500MHz stock). The captured curve is kept
# whole so raising the cap later needs no re-entry of points.
FACTORY_BASELINE_FREQ_RANGE = {"min": 1000, "max": 1500}
# The Stock preset writes the SAME points as the Low (1850) tier, with the
# ceiling held at 1500MHz. So Stock -> Low is a ceiling change only, and the
# 2000MHz point of the captured curve is not part of Stock.
STOCK_SAFE_POINTS = [dict(p) for p in FACTORY_BASELINE_SAFE_POINTS if p["frequency"] <= 1850]

# Sourced verbatim from BC250_Master_Build_Document.md, Phase 5 Step 6.
DOCUMENTED_PRESET_SAFE_POINTS = [
    {"frequency": 500, "voltage": 720},
    {"frequency": 1000, "voltage": 820},
    {"frequency": 1175, "voltage": 870},
    {"frequency": 1500, "voltage": 920},
    {"frequency": 1600, "voltage": 930},
    {"frequency": 1700, "voltage": 950},
    {"frequency": 1850, "voltage": 960},
]
DOCUMENTED_PRESET_FREQ_RANGE = {"min": 1000, "max": 1850}

DEFAULTS = {
    "freq_min": FACTORY_BASELINE_FREQ_RANGE["min"],
    "freq_max": FACTORY_BASELINE_FREQ_RANGE["max"],
    "safe_points": [dict(p) for p in STOCK_SAFE_POINTS],
    "fix_metrics": False,  # was True — confirmed on real hardware this can crash-loop the whole governor (see module docstring point 4); safer default, opt-in to the MangoHud fix instead of opt-out of a governor that actually runs
    "fix_freq": False,
    "gpu_usage_method": "busy-flag",
    "throttling": 85,
    "throttling_recovery": 75,
    "load_upper": 0.65,
    "load_lower": 0.50,
}


def documented_preset():
    """The +20/+30mV recovery table from the build doc, Phase 5 Step 6 — NOT an overclock."""
    return {
        "freq_min": DOCUMENTED_PRESET_FREQ_RANGE["min"],
        "freq_max": DOCUMENTED_PRESET_FREQ_RANGE["max"],
        "safe_points": [dict(p) for p in DOCUMENTED_PRESET_SAFE_POINTS],
    }


def factory_baseline_preset():
    """The real, as-captured baseline table — pulled live off a running board."""
    return {
        "freq_min": FACTORY_BASELINE_FREQ_RANGE["min"],
        "freq_max": FACTORY_BASELINE_FREQ_RANGE["max"],
        "safe_points": [dict(p) for p in STOCK_SAFE_POINTS],
    }


# ---------------------------------------------------------------- Real overclock presets
# Source: elektricm.github.io/amd-bc250-docs/bios/overclocking/, "Safe Overclocking
# Limits" and "Manual Overclocking > Method 2" sections. Low-end points (1000:700,
# 1500:900) are shared across all tiers per that page's own example curve; each tier
# then extends toward its documented ceiling. NOTE: frequencies above 2000MHz require
# the extended frequency-range kernel patch, which the same doc says Bazzite already
# ships pre-patched — but that specific claim was NOT verified against this board's
# actual running kernel before writing this. Worth checking
# `cat /sys/class/drm/card0/device/pp_od_clk_voltage` (expect to see 350-2230 if
# patched) before trusting the tiers above 2000MHz on a given board.
# Overclock tiers are built on THIS board family's own captured curve: every point
# up to 1850MHz is the stock curve (1850 @ 930mV is proven stable under load),
# and each tier only adds points above it. Voltages above 1850 carry ~+25mV of
# margin over the community-tested numbers (a real unit needed ~1010mV for
# 2000MHz where the community figure was 1000mV), so presets suit more boards.
# Users can load a preset into the editor and walk the voltage down; the boot
# safeguard rolls back anything that fails. Tiers: Stock 1500 / Low 1850 /
# Med 2000 / High 2100. Nothing above 2100: 2300 froze on the dev board, and
# 2225 @ 1100mV (the voltage cap) was only just stable there.
_OC_BASE = [dict(p) for p in FACTORY_BASELINE_SAFE_POINTS if p["frequency"] <= 1850]


def conservative_air_preset():
    """Low: 1850MHz on the stock curve (1850 @ 930mV — proven under load)."""
    return {
        "freq_min": 1000, "freq_max": 1850,
        "safe_points": [dict(p) for p in _OC_BASE],
    }


def tested_air_preset():
    """Med: 2000MHz @ 1035mV (about +25mV over the 1010mV one dev board needed)."""
    return {
        "freq_min": 1000, "freq_max": 2000,
        "safe_points": [dict(p) for p in _OC_BASE] + [{"frequency": 2000, "voltage": 1035}],
    }


def good_air_preset():
    """High: 2100MHz @ 1055mV. Soak-test before relying on it."""
    return {
        "freq_min": 1000, "freq_max": 2100,
        "safe_points": [dict(p) for p in _OC_BASE] + [
            {"frequency": 2000, "voltage": 1035},
            {"frequency": 2100, "voltage": 1055},
        ],
    }


# ---------------------------------------------------------------- Advanced fields
# Every other governor setting, exposed generically. (name -> (section, key, type, min, max))
# type is "int", "float", "bool", or "str". min/max are None for bool/str.
ADVANCED_FIELDS = {
    "sample_interval_ms":   ("timing.intervals",   "sample",              "int",   10,   5000),
    "adjust_interval_us":   ("timing.intervals",   "adjust",              "int",   1000, 1000000),
    "fix_metrics":          ("gpu-usage",          "fix-metrics",         "bool",  None, None),
    "fix_freq":             ("gpu-usage",          "fix-freq",            "bool",  None, None),
    "gpu_usage_method":     ("gpu-usage",          "method",              "str",   None, None),
    "flush_every":          ("gpu-usage",          "flush-every",         "int",   1,    1000),
    "dbus_enabled":         ("dbus",               "enabled",             "bool",  None, None),
    "ramp_normal":          ("timing.ramp-rates",  "normal",              "int",   1,    1000),
    "ramp_burst":           ("timing.ramp-rates",  "burst",               "int",   1,    1000),
    "burst_samples":        ("timing",             "burst-samples",       "int",   1,    1000),
    "down_events":          ("timing",             "down-events",         "int",   1,    100),
    "freq_threshold_adjust": ("frequency-thresholds", "adjust",           "int",   1,    500),
    "load_upper":           ("load-target",        "upper",               "float", 0.05, 0.95),
    "load_lower":           ("load-target",        "lower",               "float", 0.05, 0.95),
    "throttling":           ("temperature",        "throttling",          "int",   50,   100),
    "throttling_recovery":  ("temperature",        "throttling_recovery", "int",   40,   95),
}
VALID_GPU_USAGE_METHODS = {"busy-flag", "process", "kernel"}


# ---------------------------------------------------------------- Parsing --
def _parse_raw(text):
    cfg = {}

    m = re.search(r"\[frequency-range\]\s*min\s*=\s*(\d+)", text)
    if m:
        cfg["freq_min"] = int(m.group(1))
    m = re.search(r"\[frequency-range\][^\[]*max\s*=\s*(\d+)", text, re.DOTALL)
    if m:
        cfg["freq_max"] = int(m.group(1))

    # Real (uncommented) blocks only — a commented block reads
    # "# [[safe-points]]\n# frequency = ..." so "frequency" never
    # immediately follows the header without a "#", and this pattern won't match it.
    points = re.findall(r"\[\[safe-points\]\]\s*frequency\s*=\s*(\d+)\s*voltage\s*=\s*(\d+)", text)
    if points:
        cfg["safe_points"] = [{"frequency": int(f), "voltage": int(v)} for f, v in points]

    for name, (section, key, ftype, _lo, _hi) in ADVANCED_FIELDS.items():
        section_match = re.search(rf"\[{re.escape(section)}\](.*?)(?=\n\[|\Z)", text, re.DOTALL)
        if not section_match:
            continue
        block = section_match.group(1)
        # Anchored to the START of a line (allowing only leading whitespace,
        # not '#') — a real, found bug: the old pattern searched for the key
        # ANYWHERE in the section text, including inside comments. A
        # commented-out example line above the real active one (e.g.
        # "# fix-metrics = true" followed later by the real
        # "fix-metrics = false") would be matched FIRST by a bare
        # re.search, silently reporting the wrong value — exactly the kind
        # of "app shows true, real file says false" mismatch this was
        # actually causing. (?m) + ^\s* fixes this: a line starting with
        # '#' can never match, only a genuinely active key = value line can.
        if ftype == "bool":
            m = re.search(rf"(?m)^\s*{re.escape(key)}\s*=\s*(true|false)", block)
            if m:
                cfg[name] = m.group(1) == "true"
        elif ftype == "int":
            m = re.search(rf"(?m)^\s*{re.escape(key)}\s*=\s*([\d_]+)", block)
            if m:
                cfg[name] = int(m.group(1).replace("_", ""))
        elif ftype == "float":
            m = re.search(rf"(?m)^\s*{re.escape(key)}\s*=\s*([\d._]+)", block)
            if m:
                cfg[name] = float(m.group(1).replace("_", ""))
        elif ftype == "str":
            m = re.search(rf'(?m)^\s*{re.escape(key)}\s*=\s*"([^"]+)"', block)
            if m:
                cfg[name] = m.group(1)

    return cfg


def read_config():
    if not os.path.exists(CONFIG_PATH):
        cfg = dict(DEFAULTS)
        cfg["installed"] = False
        return cfg
    with open(CONFIG_PATH) as fh:
        text = fh.read()
    cfg = dict(DEFAULTS)
    cfg.update(_parse_raw(text))
    cfg["installed"] = True
    return cfg


def _validate(freq_min, freq_max, safe_points):
    if not safe_points or len(safe_points) < 2:
        raise ValueError("need at least two V/F curve points")
    freqs = [p["frequency"] for p in safe_points]
    if freqs != sorted(freqs):
        raise ValueError("safe points must be sorted by ascending frequency")
    for p in safe_points:
        if not (GPU_VOLTAGE_HARD_MIN_MV <= p["voltage"] <= GPU_VOLTAGE_HARD_MAX_MV):
            raise ValueError(
                f"voltage {p['voltage']}mV outside the hard-enforced "
                f"{GPU_VOLTAGE_HARD_MIN_MV}-{GPU_VOLTAGE_HARD_MAX_MV}mV range "
                "(below locks the GPU to 1500MHz stock; above exceeds the documented safe ceiling)"
            )
        if not (0 < p["frequency"] <= 3000):
            raise ValueError(f"frequency {p['frequency']}MHz out of a sane 0-3000MHz range")
    if freq_min is not None and freq_max is not None and freq_min > freq_max:
        raise ValueError("freq_min must be <= freq_max")


def _validate_advanced(name, value):
    section, key, ftype, lo, hi = ADVANCED_FIELDS[name]
    if ftype in ("int", "float") and not (lo <= value <= hi):
        raise ValueError(f"'{name}' value {value} outside allowed range {lo}-{hi}")
    if ftype == "str" and name == "gpu_usage_method" and value not in VALID_GPU_USAGE_METHODS:
        raise ValueError(f"'{name}' must be one of {sorted(VALID_GPU_USAGE_METHODS)}")


# ---------------------------------------------------------- Targeted edits
def _replace_scalar_in_section(text, section, key, new_value):
    """Replace `key = <number>` inside `[section] ... ` (up to the next
    top-level `[` or end of file), leaving everything else in that section
    — comments included — untouched."""
    section_pat = re.compile(rf"(\[{re.escape(section)}\].*?)(?=\n\[|\Z)", re.DOTALL)
    m = section_pat.search(text)
    if not m:
        raise ValueError(f"'[{section}]' section not found in existing config — refusing to guess where to add it")
    block = m.group(1)
    # (?m)^[ \t]* anchors to a real line start (a commented line begins with
    # '#', which this can never match past) — group 1 now captures that
    # leading whitespace too, so it's correctly preserved in the
    # replacement rather than silently stripped. Found and fixed alongside
    # the same bug in _parse_raw: without this, a commented-out example
    # line above the real active one could be silently edited (or read)
    # instead of the real line, leaving the actual setting completely
    # unchanged while looking like the save succeeded.
    new_block, n = re.subn(rf"(?m)(^[ \t]*{re.escape(key)}\s*=\s*)[\d._]+", rf"\g<1>{new_value}", block, count=1)
    if n == 0:
        raise ValueError(f"'{key}' not found inside '[{section}]' — refusing to guess where to add it")
    return text[: m.start()] + new_block + text[m.end():]


def _replace_bool_in_section(text, section, key, new_value: bool):
    """Same as _replace_scalar_in_section but for a true/false token."""
    section_pat = re.compile(rf"(\[{re.escape(section)}\].*?)(?=\n\[|\Z)", re.DOTALL)
    m = section_pat.search(text)
    if not m:
        raise ValueError(f"'[{section}]' section not found in existing config — refusing to guess where to add it")
    block = m.group(1)
    val_str = "true" if new_value else "false"
    new_block, n = re.subn(rf"(?m)(^[ \t]*{re.escape(key)}\s*=\s*)(true|false)", rf"\g<1>{val_str}", block, count=1)
    if n == 0:
        raise ValueError(f"'{key}' not found inside '[{section}]' — refusing to guess where to add it")
    return text[: m.start()] + new_block + text[m.end():]


def _replace_string_in_section(text, section, key, new_value: str):
    """Same as _replace_scalar_in_section but for a quoted string token."""
    section_pat = re.compile(rf"(\[{re.escape(section)}\].*?)(?=\n\[|\Z)", re.DOTALL)
    m = section_pat.search(text)
    if not m:
        raise ValueError(f"'[{section}]' section not found in existing config — refusing to guess where to add it")
    block = m.group(1)
    new_block, n = re.subn(rf'(?m)(^[ \t]*{re.escape(key)}\s*=\s*)"[^"]*"', rf'\g<1>"{new_value}"', block, count=1)
    if n == 0:
        raise ValueError(f"'{key}' not found inside '[{section}]' — refusing to guess where to add it")
    return text[: m.start()] + new_block + text[m.end():]


def _stage_and_apply(new_text):
    fd, staged_path = tempfile.mkstemp(prefix="zen-gpu-config-", suffix=".toml")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(new_text)
        priv_run("gpu-write-config", staged_path)
    finally:
        try:
            os.unlink(staged_path)
        except OSError:
            pass


def _replace_safe_points(text, safe_points):
    """Replace every real (uncommented) [[safe-points]] block with a fresh
    set built from `safe_points`, in one contiguous span where the old ones
    were. Commented-out example blocks elsewhere in the file are untouched."""
    block_pat = re.compile(r"\[\[safe-points\]\]\s*frequency\s*=\s*\d+\s*voltage\s*=\s*\d+\n?\n?")
    matches = list(block_pat.finditer(text))
    if not matches:
        raise ValueError("no existing [[safe-points]] blocks found to replace — refusing to guess where to add them")
    new_blocks = "".join(
        f"[[safe-points]]\nfrequency = {p['frequency']}\nvoltage = {p['voltage']}\n\n" for p in safe_points
    )
    return text[: matches[0].start()] + new_blocks + text[matches[-1].end():]


_FULL_TEMPLATE = """# managed by zen Control Center — created because no existing config.toml was found
[timing.intervals]
sample = 250
adjust = 100_000

[gpu-usage]
fix-metrics = true
fix-freq = false
method = "busy-flag" # "busy-flag" , "process" or "kernel"
flush-every = 10

[gpu]
set-method = "smu"  # "smu" or "kernel"

[dbus]
enabled = true

# Optional: set initial frequency range limits
# Both min and max can be omitted or set to 0 for no limit
[frequency-range]
min = {freq_min}    # MHz
max = {freq_max}   # MHz

# MHz/ms
[timing.ramp-rates]
normal = 1
burst = 50

# number of samples
[timing]
burst-samples = 60
down-events = 5

# MHz
[frequency-thresholds]
adjust = 10

# %
[load-target]
upper = 0.65
lower = 0.50

#°C
[temperature]
throttling = 85
throttling_recovery = 75

{safe_points_block}"""


def _render_full_template(freq_min, freq_max, safe_points):
    block = "".join(f"[[safe-points]]\nfrequency = {p['frequency']}\nvoltage = {p['voltage']}\n\n" for p in safe_points)
    return _FULL_TEMPLATE.format(freq_min=freq_min, freq_max=freq_max, safe_points_block=block.rstrip() + "\n")


def write_config(partial_cfg):
    """
    Applies freq_min/freq_max/safe_points (the curve + range, always) plus
    any ADVANCED_FIELDS keys present in partial_cfg (validated individually
    against their own min/max — see ADVANCED_FIELDS). All in one file
    write / one governor restart.
    """
    current = read_config()
    freq_min = partial_cfg.get("freq_min", current["freq_min"])
    freq_max = partial_cfg.get("freq_max", current["freq_max"])
    safe_points = partial_cfg.get("safe_points", current["safe_points"])
    _validate(freq_min, freq_max, safe_points)

    advanced_edits = {}
    for name in ADVANCED_FIELDS:
        if name in partial_cfg and partial_cfg[name] != current.get(name):
            _validate_advanced(name, partial_cfg[name])
            advanced_edits[name] = partial_cfg[name]

    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH) as fh:
            original = fh.read()
        new_text = _replace_scalar_in_section(original, "frequency-range", "min", freq_min)
        new_text = _replace_scalar_in_section(new_text, "frequency-range", "max", freq_max)
        new_text = _replace_safe_points(new_text, safe_points)
        for name, value in advanced_edits.items():
            section, key, ftype, _lo, _hi = ADVANCED_FIELDS[name]
            if ftype == "bool":
                new_text = _replace_bool_in_section(new_text, section, key, value)
            elif ftype == "str":
                new_text = _replace_string_in_section(new_text, section, key, value)
            else:
                new_text = _replace_scalar_in_section(new_text, section, key, value)
    else:
        new_text = _render_full_template(freq_min, freq_max, safe_points)
        # advanced_edits against a freshly-rendered template: template already
        # has defaults for every field, so re-apply any explicit overrides.
        for name, value in advanced_edits.items():
            section, key, ftype, _lo, _hi = ADVANCED_FIELDS[name]
            if ftype == "bool":
                new_text = _replace_bool_in_section(new_text, section, key, value)
            elif ftype == "str":
                new_text = _replace_string_in_section(new_text, section, key, value)
            else:
                new_text = _replace_scalar_in_section(new_text, section, key, value)

    _stage_and_apply(new_text)


def set_fix_freq(enabled: bool):
    """
    Toggle the governor's fix-freq flag. NOTE: verified on real hardware
    this does NOT fix the pp_dpm_sclk display defect on 8-core-unlocked
    boards (see module docstring) — it only affects the governor's internal
    control-loop math. Still a legitimate, safe governor feature to expose;
    just don't present it to the user as a display fix.
    """
    if not os.path.exists(CONFIG_PATH):
        raise ValueError("no governor config found — install/run the governor first")
    with open(CONFIG_PATH) as fh:
        original = fh.read()
    new_text = _replace_bool_in_section(original, "gpu-usage", "fix-freq", enabled)
    _stage_and_apply(new_text)


def set_fix_metrics(enabled: bool):
    """
    Toggle the governor's fix-metrics flag directly — same one-click,
    immediate-apply pattern as set_fix_freq() above, deliberately NOT the
    generic Advanced Mode batch editor. This field used to live only in
    the Advanced Mode field list (select a value, then click a SEPARATE
    "Save Advanced Settings" button elsewhere on the page) while fix-freq
    sat right next to it with its own dedicated, immediate button — a real
    inconsistency that led to a real, confusing bug report on real
    hardware: toggling the fix-metrics dropdown without a mental model
    that a distant second click was also required, so the value in the
    dropdown never actually reached the file. Giving it the same pattern
    as fix-freq removes that ambiguity entirely.
    """
    if not os.path.exists(CONFIG_PATH):
        raise ValueError("no governor config found — install/run the governor first")
    with open(CONFIG_PATH) as fh:
        original = fh.read()
    new_text = _replace_bool_in_section(original, "gpu-usage", "fix-metrics", enabled)
    _stage_and_apply(new_text)


def restart_governor():
    """
    Standalone service restart, no config change. Doesn't fix a
    deterministic crash (systemd's own Restart=on-failure already retries
    automatically on every failure) — this exists for testing whether a
    failure is timing-sensitive rather than fully deterministic, one click
    instead of a terminal round-trip. Confirmed real for the related
    fix-freq flag (crashed once, ran clean for several minutes another
    time); unconfirmed whether fix-metrics shares that sensitivity.
    """
    priv_run("gpu-governor-restart")


def revert_to_backup():
    priv_run("gpu-revert-config")


# ---------------------------------------------------------------- Boot safeguard (read side)
# Written by scripts/zen-helper.sh (gpu-safeguard-* verbs). Plain file reads —
# no privilege needed, so the UI can poll this freely.
SAFEGUARD_DIR = "/var/lib/zen-safeguard"

# (id -> (short label, builder)). Used to NAME a curve: "which preset is this?"
NAMED_PRESETS = {
    "factory_baseline": ("Stock", factory_baseline_preset),
    "documented": ("+20mV Recovery", documented_preset),
    "conservative_air": ("Low", conservative_air_preset),
    "tested_air": ("Med", tested_air_preset),
    "good_air": ("High", good_air_preset),
}


def _curve_key(cfg):
    """Identity of a curve = ceiling + the exact (MHz, mV) points. Compared
    exactly on purpose: a hand-edited curve must read as 'Custom', never be
    mislabeled as the preset it started from."""
    pts = cfg.get("safe_points") or []
    return (cfg.get("freq_max"), tuple(sorted((p["frequency"], p["voltage"]) for p in pts)))


def _custom_path():
    """Where the app saved Custom. The desktop app runs as the user; the Decky
    plugin runs as root, so there fall back to the user's home that has it."""
    own = os.path.expanduser("~/.config/zen-control-center/gpu_custom.json")
    if os.path.exists(own) or os.geteuid() != 0:
        return own
    import glob
    found = sorted(glob.glob("/home/*/.config/zen-control-center/gpu_custom.json"))
    return found[0] if found else own


def read_custom():
    """The user's saved Custom curve ({safe_points, freq_min, freq_max}) or None."""
    import json
    try:
        with open(_custom_path()) as fh:
            d = json.load(fh)
        if d.get("safe_points") and len(d["safe_points"]) >= 2:
            return d
    except (OSError, ValueError):
        pass
    return None


def custom_preset():
    d = read_custom()
    if not d:
        raise ValueError("no Custom curve saved yet")
    cfg = dict(DEFAULTS)
    cfg.update({"safe_points": d["safe_points"], "freq_min": d.get("freq_min", cfg.get("freq_min")),
                "freq_max": d.get("freq_max", cfg.get("freq_max"))})
    return cfg


def save_custom_from_running():
    """Keep the curve running right now as Custom — only once it is proven
    (5 min stable + a full clean boot) and is not one of the named presets."""
    import json
    sf = safeguard_state()
    act = sf.get("active") or {}
    if sf.get("trial"):
        raise ValueError("this curve is still on trial — it must pass the 5-minute test and one full restart first")
    if act.get("preset") not in (None, "custom"):
        raise ValueError(f"the running curve is the {act.get('label')} preset — edit it first, then save it as Custom")
    cfg = read_config()
    d = {"safe_points": [{"frequency": p["frequency"], "voltage": p["voltage"]} for p in cfg["safe_points"]],
         "freq_min": cfg.get("freq_min"), "freq_max": cfg.get("freq_max")}
    os.makedirs(os.path.dirname(_custom_path()), exist_ok=True)
    with open(_custom_path(), "w") as fh:
        json.dump(d, fh, indent=2)
    return d


def match_preset(cfg):
    key = _curve_key(cfg)
    for pid, (_label, fn) in NAMED_PRESETS.items():
        if _curve_key(fn()) == key:
            return pid
    try:
        if _curve_key(custom_preset()) == key:
            return "custom"
    except ValueError:
        pass
    return None


def describe_curve(cfg):
    """Human summary, e.g. '2000MHz @ 1010mV' (the top point + ceiling)."""
    pts = sorted(cfg.get("safe_points") or [], key=lambda p: p["frequency"])
    if not pts:
        return "unknown curve"
    top = pts[-1]
    cap = cfg.get("freq_max")
    s = f"{top['frequency']}MHz @ {top['voltage']}mV"
    if cap and cap != top["frequency"]:
        s += f" (capped {cap}MHz)"
    return s


def _name_curve(cfg):
    if not cfg or not cfg.get("safe_points"):
        return None
    pid = match_preset(cfg)
    return {
        "preset": pid,
        "label": NAMED_PRESETS[pid][0] if pid in NAMED_PRESETS else "Custom",
        "summary": describe_curve(cfg),
    }


def _read_curve_file(path):
    try:
        with open(path) as fh:
            text = fh.read()
    except OSError:
        return None
    cfg = dict(DEFAULTS)
    cfg.update(_parse_raw(text))
    return cfg


def _sg_exists(name):
    return os.path.exists(os.path.join(SAFEGUARD_DIR, name))


def _read_history(limit=10):
    out = []
    try:
        with open(os.path.join(SAFEGUARD_DIR, "history.log")) as fh:
            lines = fh.read().splitlines()
    except OSError:
        return out
    for line in lines[-limit:]:
        parts = line.split("|", 2)
        if len(parts) == 3:
            out.append({"time": parts[0], "event": parts[1], "detail": parts[2]})
    return out


def safeguard_state():
    """
    Everything the UIs need to label curves honestly:
      active       the curve running right now (preset id or Custom)
      proven       the rollback target (last curve proven by 5 min + a full boot)
      last_applied the last curve the app asked for, even if it was rolled back
      trial/stage  whether the active curve is still unproven
      rolled_back  text of the last automatic rollback ("" if none/dismissed)
      history      recent safeguard events, newest last (never cleared by Dismiss)
    """
    rolled = ""
    try:
        with open(os.path.join(SAFEGUARD_DIR, "rolled_back")) as fh:
            rolled = fh.read().strip()
    except OSError:
        pass
    when, _, notice = rolled.partition("|")
    if not notice:
        when, notice = "", rolled
    try:
        live = read_config()
    except Exception:  # noqa: BLE001
        live = None
    history = _read_history()
    return {
        "installed": os.path.isdir(SAFEGUARD_DIR),
        "trial": _sg_exists("pending") or _sg_exists("needs_boot_test"),
        "stage": "session" if _sg_exists("pending") else ("boot" if _sg_exists("needs_boot_test") else "proven"),
        "rolled_back": notice,
        "rolled_back_at": when,
        "active": _name_curve(live) if live and live.get("installed") else None,
        "proven": _name_curve(_read_curve_file(os.path.join(SAFEGUARD_DIR, "known_good.toml"))),
        "last_applied": _name_curve(_read_curve_file(os.path.join(SAFEGUARD_DIR, "last_applied.toml"))),
        "history": history,
        "rollback_count": sum(1 for h in _read_history(50) if h["event"] == "rollback"),
        # GPU: no proven curve yet means a rollback would only go back to the
        # original saved config, not to something this unit has ever proven.
        "gpu_rollback_target_proven": _sg_exists("known_good.toml"),
        # CPU permanent overclock (one-strike safeguard)
        "cpu_trial": _sg_exists("cpu_trial"),
        "cpu_stage": "session" if _sg_exists("cpu_pending") else ("boot" if _sg_exists("cpu_trial") else "proven"),
        "cpu_blocked": _sg_exists("cpu_block"),
        "cpu_has_proven": _sg_exists("cpu_known_good.conf"),
    }


def dismiss_rollback_notice():
    try:
        open(os.path.join(SAFEGUARD_DIR, "rolled_back"), "w").close()
    except OSError:
        pass
