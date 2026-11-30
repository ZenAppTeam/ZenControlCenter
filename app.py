#!/usr/bin/env python3
"""
zen Control Center
-------------------
A local web app (Flask backend + HTML/JS/Canvas UI) that wraps the already-
proven BC-250 command-line tools into one GUI: monitoring, CPU overclock,
GPU tuning, and fan curves.

The UI renders in a native OS window via pywebview (Qt/PySide6 backend —
chosen over GTK specifically because it's a pure pip package with no system
library dependency, unlike GTK's webkit2gtk, which would need rpm-ostree
package layering on immutable distros like Bazzite). If pywebview or a
working Qt backend isn't available, it falls back to opening a normal
browser tab automatically — same HTML/JS either way, just a different shell
around it.

Runs unprivileged. Only the specific write actions shell out through
pkexec to /usr/local/bin/zen-helper (installed on first privileged use),
which is the only thing that ever touches /etc, /sys, or systemctl as root.

No BIOS flashing lives here or ever will. CU control and CPU core unlock
were deliberately removed from this UI (see zen-helper.sh and
bc250-cu-live-manager.sh directly for that) — factory-set-once tools better
suited to a terminal than a GUI wrapper around them.
"""
import os
import socket
import threading
import time
import webbrowser

from flask import Flask, jsonify, request, render_template

from backend import version as version_info
from backend import monitor, gpu_tuner, fan_curve, cpu_overclock, settings, decky_manager, updater
from backend.privileged import HelperError

app = Flask(__name__)


def _json_error(exc, code=500):
    return jsonify({"ok": False, "error": str(exc)}), code


# ---------------------------------------------------------------- Monitor --
@app.route("/api/status")
def api_status():
    try:
        snap = monitor.snapshot()
        snap["app_version"] = version_info.build_info()
        return jsonify({"ok": True, "data": snap})
    except Exception as exc:  # noqa: BLE001 - surface any sensor read failure to the UI
        return _json_error(exc)



# ---------------------------------------------------------------- GPU tuner
@app.route("/api/gpu-tuner")
def api_gpu_tuner_get():
    try:
        return jsonify({"ok": True, "data": gpu_tuner.read_config()})
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/gpu-tuner", methods=["POST"])
def api_gpu_tuner_post():
    body = request.get_json(force=True)
    try:
        gpu_tuner.write_config(body)
        return jsonify({"ok": True, "data": gpu_tuner.read_config()})
    except HelperError as exc:
        return _json_error(exc, 400)
    except ValueError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/gpu-tuner/factory-baseline")
def api_gpu_tuner_factory_baseline_get():
    """Read-only: the real captured baseline table, for Simple Mode's offset slider math."""
    return jsonify({"ok": True, "data": gpu_tuner.factory_baseline_preset()})


_ALL_PRESET_FNS = {
    "factory_baseline": gpu_tuner.factory_baseline_preset,
    "documented": gpu_tuner.documented_preset,
}


@app.route("/api/gpu-tuner/custom")
def api_gpu_custom_get():
    return jsonify({"ok": True, "data": gpu_tuner.read_custom()})


@app.route("/api/gpu-tuner/custom", methods=["POST"])
def api_gpu_custom_save():
    try:
        return jsonify({"ok": True, "data": gpu_tuner.save_custom_from_running()})
    except ValueError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/cpu-overclock/custom", methods=["POST"])
def api_cpu_custom_save():
    body = request.get_json(force=True) or {}
    try:
        return jsonify({"ok": True, "data": cpu_overclock.save_custom(body.get("freq_mhz"), body.get("voltage_mv"))})
    except (ValueError, TypeError) as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/gpu-tuner/preset/<preset_id>")
def api_gpu_tuner_preset_get(preset_id):
    """Read-only: a preset's curve, so the UI can load it into the editor WITHOUT applying it."""
    if preset_id == "custom":
        try:
            return jsonify({"ok": True, "data": gpu_tuner.custom_preset()})
        except ValueError as exc:
            return _json_error(exc, 404)
    fn = _ALL_PRESET_FNS.get(preset_id) or _OC_PRESET_FNS.get(preset_id)
    if not fn:
        return _json_error(f"unknown preset '{preset_id}'", 404)
    return jsonify({"ok": True, "data": fn()})


@app.route("/api/gpu-tuner/preset/documented", methods=["POST"])
def api_gpu_tuner_documented_preset():
    """Load the one fully-sourced V/F table from the build doc (Phase 5 Step 6) and apply it."""
    try:
        gpu_tuner.write_config(gpu_tuner.documented_preset())
        return jsonify({"ok": True, "data": gpu_tuner.read_config()})
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/gpu-tuner/preset/factory_baseline", methods=["POST"])
def api_gpu_tuner_factory_baseline_preset():
    """Load the real baseline table captured from an actual running board."""
    try:
        gpu_tuner.write_config(gpu_tuner.factory_baseline_preset())
        return jsonify({"ok": True, "data": gpu_tuner.read_config()})
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


_OC_PRESET_FNS = {
    "conservative_air": gpu_tuner.conservative_air_preset,
    "tested_air": gpu_tuner.tested_air_preset,
    "good_air": gpu_tuner.good_air_preset,
}


@app.route("/api/gpu-tuner/preset/overclock/<tier>", methods=["POST"])
def api_gpu_tuner_overclock_preset(tier):
    """Real, community-sourced tiered overclock presets (see gpu_tuner.py docstring for sources)."""
    fn = _OC_PRESET_FNS.get(tier)
    if not fn:
        return _json_error(f"unknown overclock tier '{tier}'", 400)
    try:
        preset = fn()
        gpu_tuner.write_config(preset)
        return jsonify({"ok": True, "data": gpu_tuner.read_config()})
    except ValueError as exc:
        # Expected when a curve exceeds this app's own hard
        # voltage cap by design — surfaced clearly rather than silently clamped.
        return _json_error(exc, 400)
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/gpu-tuner/advanced", methods=["POST"])
def api_gpu_tuner_advanced():
    """Write any subset of gpu_tuner.ADVANCED_FIELDS in one call."""
    body = request.get_json(force=True) or {}
    unknown = set(body) - set(gpu_tuner.ADVANCED_FIELDS)
    if unknown:
        return _json_error(f"unknown advanced field(s): {sorted(unknown)}", 400)
    try:
        gpu_tuner.write_config(body)
        return jsonify({"ok": True, "data": gpu_tuner.read_config()})
    except ValueError as exc:
        return _json_error(exc, 400)
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/gpu-tuner/revert", methods=["POST"])
def api_gpu_tuner_revert():
    try:
        gpu_tuner.revert_to_backup()
        return jsonify({"ok": True, "data": gpu_tuner.read_config()})
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/gpu-tuner/restart-governor", methods=["POST"])
def api_gpu_tuner_restart_governor():
    """Standalone restart, no config change. Returns the real post-restart
    governor status so the button's result reflects whether it actually
    stayed running, not just that the command was sent."""
    try:
        gpu_tuner.restart_governor()
        return jsonify({"ok": True, "governor_status": monitor.governor_status()})
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/gpu-tuner/fix-freq", methods=["POST"])
def api_gpu_tuner_fix_freq():
    """Toggle the governor's fix-freq flag (internal control-loop correction —
    verified on real hardware NOT to fix the pp_dpm_sclk display defect)."""
    enable = bool(request.get_json(force=True).get("enable"))
    try:
        gpu_tuner.set_fix_freq(enable)
        return jsonify({"ok": True, "data": gpu_tuner.read_config()})
    except HelperError as exc:
        return _json_error(exc, 400)
    except ValueError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/gpu-tuner/fix-metrics", methods=["POST"])
def api_gpu_tuner_fix_metrics():
    """Toggle the governor's fix-metrics flag (the MangoHud/radeontop 655%
    fix) — dedicated, immediate-apply endpoint, same pattern as fix-freq
    above. Deliberately NOT part of the generic Advanced Mode batch save."""
    enable = bool(request.get_json(force=True).get("enable"))
    try:
        gpu_tuner.set_fix_metrics(enable)
        return jsonify({"ok": True, "data": gpu_tuner.read_config()})
    except HelperError as exc:
        return _json_error(exc, 400)
    except ValueError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


# ---------------------------------------------------------------- Fan curve
@app.route("/api/fan-curve")
def api_fan_curve_get():
    try:
        return jsonify({"ok": True, "data": fan_curve.read_state()})
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/fan-curve", methods=["POST"])
def api_fan_curve_post():
    body = request.get_json(force=True)
    try:
        fan_curve.write_curve(body.get("curve"))
        return jsonify({"ok": True, "data": fan_curve.read_state()})
    except HelperError as exc:
        return _json_error(exc, 400)
    except ValueError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/cu-count/refresh", methods=["POST"])
def api_cu_count_refresh():
    """Re-reads the live CU count from the CU manager (needs the helper once)."""
    try:
        return jsonify({"ok": True, "data": {"cu_count": monitor.refresh_cu_count()}})
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/fan-driver/ensure", methods=["POST"])
def api_fan_driver_ensure():
    """Loads the fan chip driver if the chip isn't visible (and sets it to load at boot)."""
    try:
        body = request.get_json(silent=True) or {}
        result = fan_curve.ensure_driver(force=bool(body.get("force")))
        return jsonify({"ok": True, "data": result})
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/fan-curve/daemon", methods=["POST"])
def api_fan_curve_daemon():
    enable = bool(request.get_json(force=True).get("enable"))
    try:
        fan_curve.set_daemon_enabled(enable)
        return jsonify({"ok": True, "data": fan_curve.read_state()})
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/fan-curve/custom", methods=["POST"])
def api_fan_curve_custom():
    """Saves the editor's current curve as the 4th preset, Custom."""
    try:
        body = request.get_json(silent=True) or {}
        fan_curve.save_custom(body.get("curve"))
        return jsonify({"ok": True, "data": fan_curve.read_state()})
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/fan-curve/preset", methods=["POST"])
def api_fan_curve_preset():
    """Same 3 presets the Decky plugin offers (backend/fan_curve.py's
    shared FAN_PRESETS) — a quick-select shortcut alongside the full
    curve editor, not a replacement for it."""
    name = request.get_json(force=True).get("name")
    try:
        fan_curve.apply_preset(name)
        return jsonify({"ok": True, "data": fan_curve.read_state()})
    except ValueError as exc:
        return _json_error(exc, 400)
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/fan-curve/manual", methods=["POST"])
def api_fan_curve_manual():
    """Direct one-shot PWM write for testing a fan curve point before saving."""
    body = request.get_json(force=True)
    try:
        fan_curve.set_manual_pwm(body.get("pwm_id"), int(body.get("percent")))
        return jsonify({"ok": True})
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


# ---------------------------------------------------------------- CPU OC
@app.route("/api/safeguard")
def api_safeguard():
    """Boot-safeguard state: is a GPU change still on trial, and did the last boot roll anything back."""
    try:
        return jsonify({"ok": True, "data": gpu_tuner.safeguard_state()})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/safeguard/dismiss", methods=["POST"])
def api_safeguard_dismiss():
    gpu_tuner.dismiss_rollback_notice()
    return jsonify({"ok": True, "data": gpu_tuner.safeguard_state()})


@app.route("/api/cpu-overclock")
def api_cpu_oc_get():
    try:
        return jsonify({"ok": True, "data": cpu_overclock.read_state()})
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/cpu-overclock/install-tool", methods=["POST"])
def api_cpu_oc_install():
    try:
        output = cpu_overclock.install_tool()
        return jsonify({"ok": True, "output": output, "data": cpu_overclock.read_state()})
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/cpu-overclock/test", methods=["POST"])
def api_cpu_oc_test():
    """Live, non-persistent test only — see backend/cpu_overclock.py for why nothing here commits to boot yet."""
    body = request.get_json(force=True) or {}
    try:
        out = cpu_overclock.test_setting(body.get("freq_mhz"), body.get("voltage_mv"))
        return jsonify({"ok": True, "output": out})
    except ValueError as exc:
        return _json_error(exc, 400)
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/cpu-overclock/test-and-keep", methods=["POST"])
def api_cpu_oc_test_and_keep():
    """Stays live until next reboot — NOT a boot-time service. See
    backend/cpu_overclock.py:test_and_keep for exactly what this does and doesn't do."""
    body = request.get_json(force=True) or {}
    try:
        out = cpu_overclock.test_and_keep(body.get("freq_mhz"), body.get("voltage_mv"))
        return jsonify({"ok": True, "output": out})
    except ValueError as exc:
        return _json_error(exc, 400)
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/cpu-overclock/auto-tune/<tier>", methods=["POST"])
def api_cpu_oc_auto_tune(tier):
    """Low/Mid/High target ceilings for bc250-detect's own built-in stepping/
    fallback logic — see backend/cpu_overclock.py:AUTO_TUNE_TIERS for sourcing."""
    try:
        out = cpu_overclock.auto_tune(tier)
        return jsonify({"ok": True, "output": out})
    except ValueError as exc:
        return _json_error(exc, 400)
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/cpu-overclock/revert-to-stock", methods=["POST"])
def api_cpu_oc_revert():
    """Not a dedicated reset API (the tool has none) — a fast detect cycle at
    the documented stock reference point, ending in the same built-in
    atexit revert every test already uses. Emergency Reboot is the only
    100%-guaranteed fallback."""
    try:
        out = cpu_overclock.revert_to_stock()
        return jsonify({"ok": True, "output": out})
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/cpu-overclock/make-permanent", methods=["POST"])
def api_cpu_oc_make_permanent():
    """Installs whatever the most recent test confirmed — never arbitrary
    values (see backend/cpu_overclock.py:make_permanent for why that's not possible)."""
    try:
        out = cpu_overclock.make_permanent()
        return jsonify({"ok": True, "output": out})
    except ValueError as exc:
        return _json_error(exc, 400)
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/cpu-overclock/remove-permanent", methods=["POST"])
def api_cpu_oc_remove_permanent():
    """Two-step undo: removes the boot-time service AND does a live revert
    to stock — confirmed both are needed (see backend/cpu_overclock.py)."""
    try:
        out = cpu_overclock.remove_permanent()
        return jsonify({"ok": True, "output": out})
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/system/reboot", methods=["POST"])
def api_system_reboot():
    """Emergency reboot — the one guaranteed revert path for any non-persistent
    test (CPU overclock, GPU curve, CU table) regardless of what any tool's
    own --keep/-k logic actually does internally."""
    try:
        from backend.privileged import run as priv_run
        priv_run("system-reboot")
        return jsonify({"ok": True})
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


# ---------------------------------------------------------------- Settings
# Deliberately no pkexec/HelperError handling anywhere in this block — these
# routes are purely cosmetic local preferences (see backend/settings.py),
# never privileged.
@app.route("/api/settings")
def api_settings_get():
    try:
        return jsonify({"ok": True, "data": settings.read_settings()})
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/settings/background", methods=["POST"])
def api_settings_background_upload():
    if "file" not in request.files:
        return _json_error("no file uploaded", 400)
    f = request.files["file"]
    try:
        data = settings.save_background(f.read(), f.mimetype)
        return jsonify({"ok": True, "data": data})
    except ValueError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/settings/background", methods=["DELETE"])
def api_settings_background_clear():
    try:
        data = settings.clear_background()
        return jsonify({"ok": True, "data": data})
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/settings/background/opacity", methods=["POST"])
def api_settings_opacity():
    body = request.get_json(force=True) or {}
    try:
        data = settings.set_opacity(body.get("opacity"))
        return jsonify({"ok": True, "data": data})
    except (ValueError, TypeError) as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/settings/background/fit", methods=["POST"])
def api_settings_fit():
    body = request.get_json(force=True) or {}
    try:
        data = settings.set_fit(body.get("fit"))
        return jsonify({"ok": True, "data": data})
    except ValueError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/settings/skin", methods=["POST"])
def api_settings_skin():
    body = request.get_json(force=True) or {}
    try:
        return jsonify({"ok": True, "data": settings.set_skin(body.get("skin"))})
    except ValueError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/settings/update-check", methods=["POST"])
def api_settings_update_check():
    body = request.get_json(force=True) or {}
    try:
        return jsonify({"ok": True, "data": settings.set_update_check(body.get("enabled", True))})
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/update/check")
def api_update_check():
    return jsonify({"ok": True, "data": updater.public_check(force=request.args.get("force") == "1")})


@app.route("/api/update/download", methods=["POST"])
def api_update_download():
    try:
        return jsonify({"ok": True, "data": updater.download()})
    except ValueError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/update/status")
def api_update_status():
    data = updater.status()
    data["result"] = updater.install_result()
    return jsonify({"ok": True, "data": data})


@app.route("/api/update/install", methods=["POST"])
def api_update_install():
    try:
        return jsonify({"ok": True, "data": updater.install()})
    except ValueError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/update/result", methods=["POST"])
def api_update_result_consume():
    return jsonify({"ok": True, "data": updater.install_result(consume=True)})


@app.route("/api/clipboard", methods=["POST"])
def api_clipboard():
    """Copy text with the desktop's own clipboard tools. The embedded web view
    often blocks scripted copying, so this is the reliable path. Tries Wayland,
    X11, then KDE's Klipper; reports which one worked, or fails honestly."""
    import shutil, subprocess
    text = (request.get_json(force=True) or {}).get("text", "")
    if not isinstance(text, str) or not text or len(text) > 4000:
        return _json_error("nothing to copy", 400)
    attempts = []
    if shutil.which("wl-copy"):
        attempts.append(("wl-copy", ["wl-copy"], True))
    if shutil.which("xclip"):
        attempts.append(("xclip", ["xclip", "-selection", "clipboard"], True))
    if shutil.which("xsel"):
        attempts.append(("xsel", ["xsel", "--clipboard", "--input"], True))
    for q in ("qdbus6", "qdbus-qt6", "qdbus"):
        if shutil.which(q):
            attempts.append(("klipper", [q, "org.kde.klipper", "/klipper", "setClipboardContents", text], False))
            break
    for name, cmd, use_stdin in attempts:
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE if use_stdin else subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if use_stdin:
                proc.stdin.write(text.encode()); proc.stdin.close()
            rc = proc.wait(timeout=4)
            if rc == 0:
                return jsonify({"ok": True, "method": name})
        except Exception:
            continue
    return _json_error("no clipboard tool available", 501)


@app.route("/api/settings/background-image")
def api_settings_background_image():
    """Serves the actual uploaded background file — lives in the user's
    ~/.config, not under static/, so it can't just be linked directly."""
    from flask import send_file
    if not os.path.exists(settings.BACKGROUND_PATH):
        return _json_error("no custom background set", 404)
    current = settings.read_settings()
    mimetype = current.get("background_mime") or "image/png"
    return send_file(settings.BACKGROUND_PATH, mimetype=mimetype)


# ---------------------------------------------------------------- Decky (Game Mode)
@app.route("/api/decky/status")
def api_decky_status():
    try:
        return jsonify({"ok": True, "data": decky_manager.status()})
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/decky/install-decky", methods=["POST"])
def api_decky_install_decky():
    try:
        out = decky_manager.install_decky_loader()
        return jsonify({"ok": True, "output": out, "data": decky_manager.status()})
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


@app.route("/api/decky/install-plugin", methods=["POST"])
def api_decky_install_plugin():
    try:
        out = decky_manager.install_plugin()
        return jsonify({"ok": True, "output": out, "data": decky_manager.status()})
    except HelperError as exc:
        return _json_error(exc, 400)
    except Exception as exc:
        return _json_error(exc)


# ---------------------------------------------------------------- UI shell
@app.route("/")
def index():
    return render_template("index.html")


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main():
    port = 8737  # fixed default; falls back to a random free port if taken
    try:
        test = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        test.bind(("127.0.0.1", port))
        test.close()
    except OSError:
        port = _free_port()

    url = f"http://127.0.0.1:{port}/"

    # Flask runs in a background thread so pywebview (which needs its own
    # event loop on the main thread for the Qt backend) can own the main
    # thread. If pywebview or a working webview backend isn't available,
    # fall back to the original behavior: open a normal browser tab and
    # block on app.run() in the main thread instead.
    server_thread = threading.Thread(
        target=lambda: app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False),
        daemon=True,
    )
    server_thread.start()
    print(f"zen Control Center running at {url}")

    # Two different, well-established mitigations for the native window's
    # "Cannot make QOpenGLContext current in a different thread" crash have
    # both failed on real hardware — disabling GPU rendering, and forcing
    # X11 instead of Wayland. That's real evidence this isn't a rendering-
    # backend tuning problem; guessing a third environment variable isn't a
    # good use of another live crash-reproduction cycle. Two escape hatches
    # instead of one more blind guess:
    #   ZEN_FORCE_BROWSER=1  — skip native windowing entirely, straight to
    #                          the browser-tab fallback below. A normal
    #                          browser tab has no Python-side Qt/OpenGL
    #                          context at all, so this whole crash class
    #                          structurally can't happen there.
    #   ZEN_DEBUG_WEBVIEW=1  — re-enable debug=True (in-app devtools) to
    #                          test whether QtWebEngine's remote-debugging
    #                          machinery is actually the trigger. Off by
    #                          default now: a full process abort is a worse
    #                          outcome than losing in-app devtools, given
    #                          it's been on for every crash seen so far.
    try:
        if os.environ.get("ZEN_FORCE_BROWSER"):
            raise RuntimeError("ZEN_FORCE_BROWSER set — skipping native window")
        os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
        os.environ.setdefault("QT_OPENGL", "software")
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
        import webview
        webview.create_window("zen Control Center", url, width=1180, height=800, min_size=(900, 620))
        # debug=True enables a right-click "Inspect Element" devtools option
        # in the native window — without it there's no way to see console.log
        # output or network errors directly, only via an external CDP
        # connection (e.g. Claude Code), which isn't something a person using
        # the app themselves has access to. Now opt-in only — see note above.
        webview.start(debug=bool(os.environ.get("ZEN_DEBUG_WEBVIEW")))
    except Exception as exc:
        print(f"Native window unavailable ({exc}) — opening in your default browser instead.")
        time.sleep(0.5)
        webbrowser.open(url)
        server_thread.join()


if __name__ == "__main__":
    main()
