"""
In-app updates from GitHub Releases (ZenAppTeam/ZenControlCenter).

Flow, all driven from the Updates tab with as few clicks as possible:
  check()      -> asks GitHub for the latest published release (read-only)
  download()   -> background download of the install zip, checked against the
                  SHA-256 that GitHub publishes for that asset
  install()    -> hands the verified zip to the privileged helper, which
                  re-verifies it, then runs the same installer used by hand,
                  after which the app relaunches itself

Nothing here runs unless a release on that exact repo carries an asset named
zen-control-center-install-vX.Y.Z.zip and a matching checksum.
"""
import hashlib
import json
import os
import re
import shlex
import subprocess
import threading
import time
import urllib.error
import urllib.request

from backend import version as version_info
from backend.privileged import HELPER_INSTALL_PATH, HelperError, _ensure_helper_installed

REPO = "ZenAppTeam/ZenControlCenter"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"
ASSET_RE = re.compile(r"^zen-control-center-install-v(\d+\.\d+\.\d+)\.zip$")
INSTALLED_BIN = "/usr/local/share/zen-tools/zen-control-center/zen-control-center"
UA = {"User-Agent": "zen-control-center-updater", "Accept": "application/vnd.github+json"}

CACHE_DIR = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "zen-control-center", "update")
RESULT_PATH = os.path.join(CACHE_DIR, "install-result.json")
LOG_PATH = os.path.join(CACHE_DIR, "install.log")

_lock = threading.Lock()
_state = {"phase": "idle", "bytes": 0, "total": 0, "error": None, "version": None}
_check_cache = {"at": 0.0, "data": None}


def _vtuple(v):
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", v or "")
    return tuple(int(x) for x in m.groups()) if m else None


def current_version():
    return version_info.build_info().get("version") or "dev"


def _get_json(url, timeout=10):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def check(force=False):
    """Latest-release lookup. Never raises: offline / rate-limited / no release
    yet all come back as a readable message, not an exception."""
    now = time.time()
    if not force and _check_cache["data"] and now - _check_cache["at"] < 600:
        return _check_cache["data"]
    cur = current_version()
    out = {"current": cur, "latest": None, "update_available": False, "notes": "", "size": 0,
           "published": None, "message": None, "repo": REPO, "installable": False}
    try:
        rel = _get_json(API_LATEST)
    except urllib.error.HTTPError as exc:
        out["message"] = ("No published release yet." if exc.code == 404
                          else f"GitHub answered {exc.code}. Try again in a few minutes.")
        _check_cache.update(at=now, data=out)
        return out
    except Exception:
        out["message"] = "Couldn't reach GitHub — check the internet connection."
        return out

    latest = rel.get("tag_name", "").lstrip("v")
    out.update(latest=latest, notes=(rel.get("body") or "")[:6000], published=rel.get("published_at"))
    assets = {a.get("name"): a for a in rel.get("assets", [])}
    zip_asset = next((a for n, a in assets.items() if n and ASSET_RE.match(n)), None)
    if zip_asset:
        out["size"] = zip_asset.get("size", 0)
        out["installable"] = zip_asset["browser_download_url"].startswith(DOWNLOAD_PREFIX)
    lv, cv = _vtuple(latest), _vtuple(cur)
    out["update_available"] = bool(lv and (cv is None or lv > cv))
    if out["update_available"] and not out["installable"]:
        out["message"] = "A newer release exists but has no install package attached yet."
    elif not out["update_available"]:
        out["message"] = "You're on the latest version."
    out["_zip"] = zip_asset
    out["_sha_asset"] = assets.get(zip_asset["name"] + ".sha256") if zip_asset else None
    _check_cache.update(at=now, data=out)
    return out


def public_check(force=False):
    d = dict(check(force))
    d.pop("_zip", None); d.pop("_sha_asset", None)
    return d


def _expected_sha(info):
    zip_asset, sha_asset = info.get("_zip"), info.get("_sha_asset")
    digest = (zip_asset or {}).get("digest") or ""
    from_api = digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else None
    from_file = None
    if sha_asset and sha_asset["browser_download_url"].startswith(DOWNLOAD_PREFIX):
        req = urllib.request.Request(sha_asset["browser_download_url"], headers=UA)
        with urllib.request.urlopen(req, timeout=15) as resp:
            tok = resp.read(4096).decode(errors="replace").split()
            from_file = tok[0].lower() if tok else None
    ok = lambda s: bool(s and re.fullmatch(r"[0-9a-f]{64}", s))
    if ok(from_api) and ok(from_file) and from_api != from_file:
        raise RuntimeError("the two published checksums disagree — refusing to continue")
    sha = from_file if ok(from_file) else from_api
    if not ok(sha):
        raise RuntimeError("this release has no published checksum, so it can't be verified")
    return sha


def status():
    with _lock:
        return dict(_state, current=current_version())


def _set(**kw):
    with _lock:
        _state.update(kw)


def _download_worker(info):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        for f in os.listdir(CACHE_DIR):
            if f.endswith(".zip") or f.endswith(".part"):
                try: os.remove(os.path.join(CACHE_DIR, f))
                except OSError: pass
        sha = _expected_sha(info)
        asset = info["_zip"]
        dest = os.path.join(CACHE_DIR, asset["name"])
        _set(phase="downloading", bytes=0, total=asset.get("size", 0), error=None, version=info["latest"], sha=sha)
        req = urllib.request.Request(asset["browser_download_url"], headers=UA)
        h = hashlib.sha256()
        with urllib.request.urlopen(req, timeout=30) as resp, open(dest + ".part", "wb") as fh:
            done = 0
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk); h.update(chunk); done += len(chunk)
                _set(bytes=done)
        _set(phase="verifying")
        if h.hexdigest() != sha:
            os.remove(dest + ".part")
            raise RuntimeError("download failed its checksum — it was damaged or tampered with. Nothing was installed.")
        os.replace(dest + ".part", dest)
        _set(phase="ready", path=dest, bytes=os.path.getsize(dest))
    except Exception as exc:
        _set(phase="error", error=str(exc))


def download():
    info = check(force=True)
    if not info.get("update_available") or not info.get("installable"):
        raise ValueError(info.get("message") or "no update to download")
    with _lock:
        if _state["phase"] in ("downloading", "verifying", "installing"):
            return dict(_state)
        _state.update(phase="downloading", bytes=0, total=info["size"], error=None, version=info["latest"])
    threading.Thread(target=_download_worker, args=(info,), daemon=True).start()
    return status()


_RELAUNCH = r'''
BIN="$5"
echo "asking for permission" >"$LOG"
# The password prompt appears now, while the app is still open. The installer
# stops the app itself once permission is given.
pkexec "$1" app-update-install "$2" "$3" "$4" >>"$LOG" 2>&1
rc=$?
printf '{"rc": %s, "version": "%s", "time": %s}\n' "$rc" "$4" "$(date +%s)" >"$RESULT"
if [ "$rc" -eq 0 ]; then
  rm -f "$2"
  i=0
  while pgrep -f "^$BIN" >/dev/null 2>&1 && [ "$i" -lt 30 ]; do sleep 0.5; i=$((i+1)); done
  pkill -9 -f "^$BIN" >/dev/null 2>&1
  sleep 1
  exec setsid nohup "$BIN" >/dev/null 2>&1
fi
# Failed or cancelled: the old app is still running untouched. Only reopen it
# if something stopped it.
pgrep -f "^$BIN" >/dev/null 2>&1 || exec setsid nohup "$BIN" >/dev/null 2>&1
'''


def _clean_env():
    """Environment for launching a fresh copy of this one-file app.

    A PyInstaller one-file app marks its environment (_PYI_*, _MEIPASS2,
    LD_LIBRARY_PATH -> its temp folder). A copy started with those still set
    thinks it is a child of the running app and tries to reuse its temp
    folder, which is deleted the moment the old app exits — so it never
    opens. Start from a clean, top-level environment instead."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI_") and k != "_MEIPASS2"}
    orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if orig is not None:
        env["LD_LIBRARY_PATH"] = orig
    elif getattr(__import__("sys"), "frozen", False):
        env.pop("LD_LIBRARY_PATH", None)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def install():
    st = status()
    if st["phase"] != "ready" or not st.get("path") or not os.path.exists(st["path"]):
        raise ValueError("nothing downloaded and verified yet")
    _ensure_helper_installed()      # the new helper verb must exist; one prompt only if it's out of date
    try: os.remove(RESULT_PATH)
    except OSError: pass
    env = _clean_env()
    env.update(LOG=LOG_PATH, RESULT=RESULT_PATH)
    _set(phase="installing")
    # Detached: the installer stops this very app, so the relaunch has to live outside it.
    subprocess.Popen(
        ["setsid", "sh", "-c", _RELAUNCH, "zen-update", HELPER_INSTALL_PATH, st["path"], st["sha"], st["version"], INSTALLED_BIN],
        env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return status()


def install_result(consume=False):
    """Outcome of the last install, for the app that survives it (failure) or
    the new app that starts after it (success)."""
    try:
        with open(RESULT_PATH) as fh:
            res = json.load(fh)
    except (OSError, ValueError):
        return None
    if time.time() - res.get("time", 0) > 3600:
        return None
    if res.get("rc") != 0:
        try:
            with open(LOG_PATH) as fh:
                res["log"] = fh.read()[-600:]
        except OSError:
            res["log"] = ""
    if consume:
        try: os.remove(RESULT_PATH)
        except OSError: pass
    return res
