"""
zen Quick Access — Decky plugin backend.

Scope, deliberately narrow: monitoring, CPU overclock presets, GPU
overclock presets. CU control and fan control were removed from this
surface entirely — not because they're unsafe, but to keep Game Mode's
one-handed, no-keyboard surface small and focused. Both stay fully
available in the desktop app.

GPU presets exclude the "documented" (+20mV) tier on purpose, by request —
only factory_baseline/conservative_air/tested_air/good_air are
reachable here, labeled Stock/Low/Mid/High.

Every action calls the SAME already-tested backend/*.py modules the
desktop app uses — no logic duplicated here.
"""
import asyncio
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import decky

from backend import cpu_overclock, fan_curve, gpu_tuner, monitor
from backend import version as version_info

# name shown in the UI -> preset function. Order matters (UI renders in
# this order). "documented" (+20mV) deliberately excluded per request.
GPU_PRESETS = {
    "stock": ("Stock", gpu_tuner.factory_baseline_preset),
    "low": ("Low", gpu_tuner.conservative_air_preset),
    "mid": ("Mid", gpu_tuner.tested_air_preset),
    "high": ("High", gpu_tuner.good_air_preset),
}

# Each preset's real freq_max, used to detect which one (if any) is
# currently live — read once at import time from the actual preset
# functions rather than hand-typed a second time, so this can't drift
# out of sync with GPU_PRESETS above.
GPU_TIER_FREQ_MAX = {name: preset_fn()["freq_max"] for name, (_, preset_fn) in GPU_PRESETS.items()}

# CPU tiers shown here — "stock" isn't in AUTO_TUNE_TIERS (it's a distinct
# action: revert_to_stock() for test, remove_permanent() for permanent,
# not a frequency/voltage pair to auto_tune()), the other four are.
CPU_TIER_ORDER = ["stock", "low", "mid", "high"]

# Each tier's real, unique frequency — used to detect which one is
# currently confirmed by checking whether that exact number appears in
# the raw confirmed-config text. Deliberately NOT parsing the file's
# structure (bc250-detect is a third-party tool; its exact format isn't
# confirmed documentation, just observed) — checking for one known,
# unique number as a substring is a much weaker, safer assumption than
# assuming a specific field layout, and these five numbers don't overlap
# with each other as substrings (confirmed: 3500/3700/3900/3950/4000).
CPU_TIER_FREQ = {"stock": 3500, "low": 3700, "mid": 3850, "high": 3950}


def _ok(data=None):
    return {"ok": True, "data": data}


def _err(exc):
    return {"ok": False, "error": str(exc)}


def _read_skin():
    """Skin chosen in the desktop app (settings.json, per user). Decky runs
    as root, so look in the real user's home rather than root's."""
    paths = [os.path.expanduser("~/.config/zen-control-center/settings.json")]
    paths += sorted(glob.glob("/home/*/.config/zen-control-center/settings.json"))
    for path in paths:
        try:
            with open(path) as fh:
                skin = json.load(fh).get("skin")
            if skin in ("default", "steampunk", "teamred", "neon"):
                return skin
        except (OSError, ValueError):
            continue
    return "default"


class Plugin:
    async def get_skin(self) -> dict:
        return _ok(_read_skin())

    # ---------------------------------------------------------------- status
    async def get_monitor(self) -> dict:
        """Lightweight, fast-polled — JUST monitor.snapshot(), same as the
        desktop app's own /api/status. Split out from get_status() below
        after a real, confirmed slowdown: bundling gauge data together
        with GPU config, fan daemon status (its own systemctl subprocess
        call), CPU state, and three tier-matching loops meant the gauges'
        update rate was bottlenecked by all of that extra work every poll,
        even though none of it changes as fast as temps/clocks do."""
        try:
            return _ok(monitor.snapshot())
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    async def get_status(self) -> dict:
        try:
            gpu_config = gpu_tuner.read_config()
            fan_state = fan_curve.read_state()
            # Match live state back to a known tier/preset, for the "which
            # one is currently active" indicator on each button. None if
            # the live value doesn't exactly match any known preset (e.g.
            # a curve/frequency set some other way, like Advanced Mode).
            active_gpu_tier = next(
                (tier for tier, freq_max in GPU_TIER_FREQ_MAX.items() if gpu_config.get("freq_max") == freq_max),
                None,
            )
            _sg = gpu_tuner.safeguard_state()
            _sg_map = {"factory_baseline": "stock", "conservative_air": "low", "tested_air": "mid",
                       "good_air": "high", "custom": "custom"}
            _sg_tier = lambda d: _sg_map.get((d or {}).get("preset"))
            if _sg.get("active"):
                active_gpu_tier = _sg_tier(_sg["active"])
            active_fan_curve = next(
                (name for name, (_, points) in fan_curve.FAN_PRESETS.items()
                 if fan_state.get("curve") and fan_state["curve"].get("points") == points),
                None,
            )
            _custom = fan_curve.read_custom()
            if active_fan_curve is None and _custom and fan_state.get("curve") \
                    and fan_state["curve"].get("points") == _custom["points"]:
                active_fan_curve = "custom"
            cpu_state = cpu_overclock.read_state()
            # Custom presets exist only once saved in the desktop app (after
            # passing the safeguard); the buttons appear only then.
            gpu_custom = gpu_tuner.read_custom()
            cpu_custom = cpu_overclock.read_custom()
            gpu_presets = {k: v[0] for k, v in GPU_PRESETS.items()}
            cpu_tiers = list(CPU_TIER_ORDER)
            if gpu_custom:
                gpu_presets["custom"] = "Custom"
            if cpu_custom:
                cpu_tiers.append("custom")
            # "Active" only when a permanent service really applies the saved
            # config at boot. The saved file alone is just the last TEST's
            # result and can describe an overclock that isn't applied.
            active_cpu_tier = next(
                (tier for tier, freq in CPU_TIER_FREQ.items() if cpu_state.get("active_freq_mhz") == freq),
                None,
            )
            if active_cpu_tier is None and cpu_custom and cpu_state.get("active_freq_mhz") == cpu_custom["freq_mhz"]:
                active_cpu_tier = "custom"
            tested_cpu_tier = next(
                (tier for tier, freq in CPU_TIER_FREQ.items() if cpu_state.get("saved_freq_mhz") == freq),
                None,
            )
            return _ok({
                "monitor": monitor.snapshot(),
                "cpu_oc": cpu_state,
                "active_cpu_tier": active_cpu_tier,
                "tested_cpu_tier": tested_cpu_tier,
                "gpu_config": gpu_config,
                "gpu_presets": gpu_presets,
                "gpu_custom": ({"freq_max": gpu_custom.get("freq_max")} if gpu_custom else None),
                "cpu_custom": cpu_custom,
                "active_gpu_tier": active_gpu_tier,
                "cpu_tiers": cpu_tiers,
                "fan_curves": {**{k: v[0] for k, v in fan_curve.FAN_PRESETS.items()}, "custom": "Custom"},
                "active_fan_curve": active_fan_curve,
                "fan": fan_state,
                "safeguard": _sg,
                "app_version": version_info.build_info(),
                "proven_gpu_tier": _sg_tier(_sg.get("proven")),
                "last_gpu_tier": _sg_tier(_sg.get("last_applied")),
            })
        except Exception as exc:  # noqa: BLE001 — surface to frontend, don't crash the plugin
            return _err(exc)

    async def get_safeguard(self) -> dict:
        try:
            return _ok({"safeguard": gpu_tuner.safeguard_state()})
        except Exception as exc:  # noqa: BLE001
            return _err(exc)

    # ---------------------------------------------------------------- GPU
    async def gpu_apply_preset(self, name: str) -> dict:
        if name != "custom" and name not in GPU_PRESETS:
            return _err(ValueError(f"unknown preset '{name}' — must be one of {sorted(GPU_PRESETS)}"))
        try:
            if name == "custom":
                gpu_tuner.write_config(gpu_tuner.custom_preset())
                return _ok(gpu_tuner.read_config())
            _, preset_fn = GPU_PRESETS[name]
            gpu_tuner.write_config(preset_fn())
            return _ok(gpu_tuner.read_config())
        except Exception as exc:  # noqa: BLE001 — widened after two real bugs (bundled-path checks) threw a type this originally didn't catch
            return _err(exc)

    async def gpu_revert(self) -> dict:
        try:
            gpu_tuner.revert_to_backup()
            return _ok(gpu_tuner.read_config())
        except Exception as exc:  # noqa: BLE001 — widened, same reasoning as the other action methods
            return _err(exc)

    # ---------------------------------------------------------------- CPU
    async def cpu_test_tier(self, tier: str) -> dict:
        if tier != "custom" and tier not in CPU_TIER_ORDER:
            return _err(ValueError(f"unknown tier '{tier}' — must be one of {CPU_TIER_ORDER}"))
        try:
            if tier == "stock":
                out = cpu_overclock.revert_to_stock()
            elif tier == "custom":
                c = cpu_overclock.read_custom()
                if not c:
                    raise ValueError("no Custom CPU preset saved yet")
                out = cpu_overclock.test_setting(c["freq_mhz"], c["voltage_mv"])
            else:
                out = cpu_overclock.auto_tune(tier)
            return _ok({"output": out, "state": cpu_overclock.read_state()})
        except Exception as exc:  # noqa: BLE001 — widened after two real bugs (bundled-path checks) threw a type this originally didn't catch
            return _err(exc)

    async def cpu_make_permanent(self, tier: str) -> dict:
        """For "stock": removes any installed permanent overclock service
        (so boot-time behavior returns to stock too). For every other
        tier: installs whatever the most recent cpu_test_tier() call for
        that tier confirmed — matches make_permanent()'s own real
        behavior (uses the last test result, not fresh values), so the
        UI should only enable this right after a matching test."""
        if tier != "custom" and tier not in CPU_TIER_ORDER:
            return _err(ValueError(f"unknown tier '{tier}' — must be one of {CPU_TIER_ORDER}"))
        try:
            if tier == "stock":
                out = cpu_overclock.remove_permanent()
            else:
                out = cpu_overclock.make_permanent()
            return _ok({"output": out, "state": cpu_overclock.read_state()})
        except Exception as exc:  # noqa: BLE001 — widened after two real bugs (bundled-path checks) threw a type this originally didn't catch
            return _err(exc)

    # ---------------------------------------------------------------- Fan
    async def fan_apply_curve(self, name: str) -> dict:
        try:
            fan_curve.apply_preset(name)
            return _ok(fan_curve.read_state())
        except Exception as exc:  # noqa: BLE001 — widened after two real bugs (bundled-path checks) threw a type this originally didn't catch
            return _err(exc)

    # ---------------------------------------------------------------- lifecycle
    async def _main(self):
        self.loop = asyncio.get_event_loop()
        decky.logger.info("zen Quick Access loaded")
        # Newer Bazzite kernels ship the fan-chip driver but never load it, so
        # no fan chip appears. Load it (and set it to load at boot) if missing.
        try:
            res = await self.loop.run_in_executor(None, fan_curve.ensure_driver)
            decky.logger.info(f"fan driver check: {res}")
        except Exception as exc:  # noqa: BLE001
            decky.logger.error(f"fan driver check failed: {exc}")

    async def _unload(self):
        decky.logger.info("zen Quick Access unloaded")

    async def _uninstall(self):
        decky.logger.info("zen Quick Access uninstalled — no plugin-owned state to clean up "
                           "(all real state lives in the same files the desktop app manages)")
