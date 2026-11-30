"""
App version. Single source of truth is the VERSION file at the project root
(bumped by release.sh), bundled into the PyInstaller binary and copied into
the Decky plugin folder. BUILD_INFO.json (written by release.sh) carries the
build timestamp. Falls back to "dev" when run from a source checkout without
them, so a version is never silently wrong.
"""
import json
import os
import sys


def _base_dirs():
    here = os.path.dirname(os.path.abspath(__file__))
    dirs = []
    if getattr(sys, "_MEIPASS", None):
        dirs.append(sys._MEIPASS)
    dirs += [os.path.dirname(here), here, os.path.join(os.path.dirname(here), "decky-plugin")]
    return dirs


def _read(name):
    for d in _base_dirs():
        try:
            with open(os.path.join(d, name)) as fh:
                return fh.read().strip()
        except OSError:
            continue
    return None


def version():
    return _read("VERSION") or "dev"


def build_info():
    raw = _read("BUILD_INFO.json")
    try:
        info = json.loads(raw) if raw else {}
    except ValueError:
        info = {}
    return {"version": version(), "build_date": info.get("build_date"), "channel": info.get("channel")}
