"""
Settings tab — app-level UI preferences (custom background image, opacity).
Deliberately unprivileged: these are purely cosmetic, stored in the
invoking user's own home directory, never touch hardware or need root —
same reasoning as why fan-daemon status checks don't need pkexec, just
applied more broadly here since NOTHING in this module is privileged.
"""
import json
import os

SETTINGS_DIR = os.path.expanduser("~/.config/zen-control-center")
SETTINGS_PATH = os.path.join(SETTINGS_DIR, "settings.json")
BACKGROUND_PATH = os.path.join(SETTINGS_DIR, "background.img")  # extension-agnostic; real type tracked in settings.json

DEFAULTS = {
    "has_custom_background": False,
    "background_opacity": 0.35,  # how strongly the background shows through (0=invisible, 1=full brightness)
    "background_mime": None,
    "skin": "default",
    "update_check_on_launch": True,
    "background_fit": "fill",  # fill (cover, crops to fill) | fit (contain, no crop) | stretch | center | tile
}

ALLOWED_MIME_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15MB — generous for a desktop wallpaper, not unbounded
ALLOWED_FIT_MODES = {"fill", "fit", "stretch", "center", "tile"}
ALLOWED_SKINS = {"default", "steampunk", "teamred", "neon"}


def _ensure_dir():
    os.makedirs(SETTINGS_DIR, exist_ok=True)


def read_settings():
    if not os.path.exists(SETTINGS_PATH):
        return dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH) as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return dict(DEFAULTS)
    merged = dict(DEFAULTS)
    merged.update(data)
    # Cross-check the flag against the real file, not just what the JSON claims —
    # avoids a stale "has_custom_background: true" if the image file itself
    # somehow got deleted outside the app.
    merged["has_custom_background"] = os.path.exists(BACKGROUND_PATH) and merged.get("background_mime") is not None
    return merged


def _write_settings(settings):
    _ensure_dir()
    with open(SETTINGS_PATH, "w") as fh:
        json.dump(settings, fh, indent=2)


def save_background(file_bytes, mime_type):
    if mime_type not in ALLOWED_MIME_TYPES:
        raise ValueError(f"unsupported image type '{mime_type}' — use PNG, JPEG, or WEBP")
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError(f"image too large ({len(file_bytes)} bytes) — max {MAX_UPLOAD_BYTES} bytes")
    _ensure_dir()
    with open(BACKGROUND_PATH, "wb") as fh:
        fh.write(file_bytes)
    settings = read_settings()
    settings["background_mime"] = mime_type
    settings["has_custom_background"] = True
    _write_settings(settings)
    return settings


def set_opacity(value):
    value = float(value)
    if not (0.0 <= value <= 1.0):
        raise ValueError("opacity must be between 0 and 1")
    settings = read_settings()
    settings["background_opacity"] = value
    _write_settings(settings)
    return settings


def set_fit(mode):
    if mode not in ALLOWED_FIT_MODES:
        raise ValueError(f"unknown fit mode '{mode}' — must be one of {sorted(ALLOWED_FIT_MODES)}")
    settings = read_settings()
    settings["background_fit"] = mode
    _write_settings(settings)
    return settings


def set_skin(name):
    if name not in ALLOWED_SKINS:
        raise ValueError(f"unknown skin '{name}' — must be one of {sorted(ALLOWED_SKINS)}")
    settings = read_settings()
    settings["skin"] = name
    _write_settings(settings)
    return settings


def set_update_check(enabled):
    settings = read_settings()
    settings["update_check_on_launch"] = bool(enabled)
    _write_settings(settings)
    return settings


def clear_background():
    if os.path.exists(BACKGROUND_PATH):
        os.remove(BACKGROUND_PATH)
    settings = read_settings()
    settings["background_mime"] = None
    settings["has_custom_background"] = False
    _write_settings(settings)
    return settings
